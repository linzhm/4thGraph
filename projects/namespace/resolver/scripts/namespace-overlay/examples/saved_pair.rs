//! Two loopback hosts, no chain authority. Serve evidence only after import.
use bsv_overlay_host::{Answer, Host, LocalServer, LookupError, LookupService, TopicManager};
use namespace_overlay_local::Namespace;
use namespace_reference::{
    leased_zone::Head,
    saved_owner::{SavedOwner, NAME},
};
use serde_json::{json, Value};
use std::{
    process::Command,
    sync::{Arc, Mutex},
    thread,
    time::Duration,
};

struct Fixture {
    old: Namespace,
    selected: Mutex<Option<SavedOwner>>,
    question: Value,
}
impl TopicManager for Fixture {
    fn topic(&self) -> &'static str {
        self.old.topic()
    }
}
impl LookupService for Fixture {
    fn service(&self) -> &'static str {
        self.old.service()
    }
    fn lookup(&self, q: &Value) -> Result<Answer, LookupError> {
        if q != &self.question {
            return Err(LookupError::Invalid);
        }
        let selected = self.selected.lock().unwrap();
        match selected.as_ref() {
            None => self.old.lookup(q),
            Some(owner) => Ok(Answer::Freeform(owner.packet().clone())),
        }
    }
}
fn host() -> (Arc<Fixture>, LocalServer) {
    let h: [Head; 2] =
        serde_json::from_str(include_str!("../../namespace-app/heads.json")).unwrap();
    let old = Namespace::new([
        serde_json::from_str(include_str!("../../namespace-app/heads-99.json")).unwrap(),
        h.clone(),
    ]);
    old.select(1, include_bytes!("../../namespace-app/proof.json"));
    let module = Arc::new(Fixture {
        old,
        selected: Mutex::new(None),
        question: json!({"operation":"record","name":NAME,"kind":"A","height":h[0].height,"target":h[0].target}),
    });
    let mut host = Host::default();
    host.register(module.clone()).unwrap();
    (module, host.bind().unwrap())
}
fn pull((module, server): &(Arc<Fixture>, LocalServer)) -> Value {
    let addr = server.address();
    assert!(addr.ip().is_loopback());
    thread::scope(|s| {
        let task = s.spawn(|| server.serve_one(Duration::from_secs(5)).unwrap());
        let reply = Command::new("curl")
            .args([
                "-q",
                "--noproxy",
                "*",
                "--max-time",
                "4",
                "--max-filesize",
                "65536",
                "-fsS",
                "-H",
                "Content-Type: application/json",
                "--data-binary",
                &json!({"service":module.service(),"query":module.question}).to_string(),
                &format!("http://{addr}/lookup"),
            ])
            .output()
            .unwrap();
        assert!(reply.status.success() && task.join().unwrap());
        serde_json::from_slice(&reply.stdout).unwrap()
    })
}
fn check(reply: &Value) -> SavedOwner {
    assert_eq!(reply["type"], "freeform");
    assert!(reply["result"].get("value").is_none());
    SavedOwner::from_peer(reply["result"].clone()).unwrap()
}
fn main() {
    let a = host();
    let b = host();
    for peer in [&a, &b] {
        assert!(pull(peer)["result"]["value"].is_string());
        let counts = peer.0.old.counts();
        assert!(pull(peer)["result"]["value"].is_string());
        assert_eq!(counts[1], peer.0.old.counts()[1]);
    }
    let path = std::env::args_os().nth(1).unwrap();
    *a.0.selected.lock().unwrap() = Some(SavedOwner::read(std::path::Path::new(&path)).unwrap());
    let response = pull(&a);
    *b.0.selected.lock().unwrap() = Some(check(&response));
    for peer in [&a, &b] {
        let reply = pull(peer);
        let verified = check(&reply);
        assert_eq!(verified.report()["resolution"], "unavailable");
        assert_eq!(verified.report()["chain_verified"], false);
        println!("{reply}");
    }
}
