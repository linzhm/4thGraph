// Test-only BRC-24 freeform carriage. BRC-136 does not assign HTTP endpoints.
use super::*;
use bsv_overlay_host::{
    archive::{Anchor, AnchorPeer, LocalPeer},
    AdmissionError, Answer, LookupError, LookupService, TopicManager,
};
use std::{
    net::SocketAddr,
    sync::{OnceLock, Weak},
};
const T: &str = "tm_large";
const H: u32 = 106;
const LS: &str = "ls_test_anchors";
#[derive(Default)]
pub struct Carrier(pub OnceLock<Weak<LocalServer>>);
impl TopicManager for Carrier {
    fn topic(&self) -> &'static str {
        "tm_test_anchors"
    }
}
impl LookupService for Carrier {
    fn service(&self) -> &'static str {
        LS
    }
    fn lookup(&self, q: &Value) -> Result<Answer, LookupError> {
        let s = self
            .0
            .get()
            .and_then(Weak::upgrade)
            .ok_or(LookupError::Unavailable)?;
        let p = LocalPeer {
            server: &s,
            genesis: H,
        };
        let unavailable = |_| LookupError::Unavailable;
        let result = if q == &json!(["TIP_ANCHOR_REQUEST", T]) {
            let (t, h, r) = p.tip_anchor_request(T).map_err(unavailable)?;
            json!(["TIP_ANCHOR_RESPONSE", t, h, hex::encode(r)])
        } else if q == &json!(["HEIGHT_RANGE_REQUEST", T, H, H]) {
            let a = p
                .height_range_request(T, H, H)
                .map_err(unavailable)?
                .pop()
                .ok_or(LookupError::Unavailable)?;
            json!(["HEIGHT_RANGE_RESPONSE",[{"topic":a.topic,"blockHeight":a.height,"blockHash":hex::encode(a.hash),"basmRoot":hex::encode(a.basm),"admittedCount":a.count}]])
        } else if q == &json!(["ADMITTED_LIST_REQUEST", T, H]) {
            let rows = p
                .admitted_list_request(T, H)
                .map_err(unavailable)?
                .into_iter()
                .map(|(i, id)| json!([i, hex::encode(id)]))
                .collect::<Vec<_>>();
            json!(["ADMITTED_LIST_RESPONSE", rows])
        } else {
            return Err(LookupError::Invalid);
        };
        Ok(Answer::Freeform(result))
    }
}
struct Client(SocketAddr);
impl Client {
    fn query(&self, service: &str, q: Value) -> Value {
        assert!(self.0.ip().is_loopback());
        let out = Command::new("curl")
            .args([
                "-q",
                "--noproxy",
                "*",
                "-fsS",
                "--max-time",
                "5",
                "-H",
                "Content-Type: application/json",
                "--data-binary",
                &json!({"service":service,"query":q}).to_string(),
                &format!("http://{}/lookup", self.0),
            ])
            .output()
            .unwrap();
        assert!(out.status.success());
        serde_json::from_slice(&out.stdout).unwrap()
    }
    fn pair(&self, q: Value, response: &str) -> Value {
        let answer = self.query(LS, q);
        assert_eq!(answer["type"], "freeform");
        let r = &answer["result"];
        assert_eq!(r[0], response);
        r.clone()
    }
}
fn hash(v: &Value) -> [u8; 32] {
    hex::decode(v.as_str().unwrap())
        .unwrap()
        .try_into()
        .unwrap()
}
impl AnchorPeer for Client {
    fn genesis(&self) -> u32 {
        H
    }
    fn tip_anchor_request(&self, t: &str) -> Result<(String, u32, [u8; 32]), AdmissionError> {
        let r = self.pair(json!(["TIP_ANCHOR_REQUEST", t]), "TIP_ANCHOR_RESPONSE");
        Ok((
            r[1].as_str().unwrap().into(),
            serde_json::from_value(r[2].clone()).unwrap(),
            hash(&r[3]),
        ))
    }
    fn height_range_request(&self, t: &str, l: u32, h: u32) -> Result<Vec<Anchor>, AdmissionError> {
        let r = self.pair(
            json!(["HEIGHT_RANGE_REQUEST", t, l, h]),
            "HEIGHT_RANGE_RESPONSE",
        );
        Ok(r[1]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| Anchor {
                topic: a["topic"].as_str().unwrap().into(),
                height: serde_json::from_value(a["blockHeight"].clone()).unwrap(),
                hash: hash(&a["blockHash"]),
                basm: hash(&a["basmRoot"]),
                count: serde_json::from_value(a["admittedCount"].clone()).unwrap(),
            })
            .collect())
    }
    fn admitted_list_request(
        &self,
        t: &str,
        h: u32,
    ) -> Result<Vec<(u32, [u8; 32])>, AdmissionError> {
        let r = self.pair(
            json!(["ADMITTED_LIST_REQUEST", t, h]),
            "ADMITTED_LIST_RESPONSE",
        );
        Ok(r[1]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| (serde_json::from_value(a[0].clone()).unwrap(), hash(&a[1])))
            .collect())
    }
}
pub fn receive(b: &LocalServer, addr: SocketAddr, warm: bool, tx: &str) {
    let c = Client(addr);
    let got = b
        .reconcile_one(T, H, &c, |id| {
            assert!(!warm);
            let r = c.query("ls_large", json!({"txid":hex::encode(id),"outputIndex":1}));
            assert_eq!(r["type"], "output-list");
            assert_eq!(r["outputs"][0]["outputIndex"], 1);
            Ok(serde_json::from_value(r["outputs"][0]["beef"].clone()).unwrap())
        })
        .unwrap();
    assert_eq!(got.map(hex::encode).as_deref(), (!warm).then_some(tx));
    let blocks = b.topic_blocks(T, H).unwrap();
    let tac = hex::encode(blocks[&H].tac.unwrap());
    assert_eq!(
        tac,
        "fc4f507bd358bba4615ed68d680cee88fc94d67f22fdee3406a7efc58e121707"
    );
    assert!(b
        .topic_blocks("tm_confirmed_archive", H)
        .unwrap()
        .is_empty());
    for _ in 0..2 {
        let result = http(
            b,
            "/lookup",
            "Content-Type: application/json",
            json!({"service":"ls_large","query":{"txid":tx,"outputIndex":1}})
                .to_string()
                .as_bytes(),
            200,
        );
        assert_eq!(
            result["outputs"][0]["beef"].as_array().unwrap().len(),
            25241
        );
    }
    println!(
        "receiver PID={} warm={warm} local queries=2 tac={tac}",
        std::process::id()
    );
}
pub fn run(a: &LocalServer, dir: &std::path::Path, tx: &str) {
    fs::create_dir(dir).unwrap();
    for (phase, n) in [("cold", 4), ("restart", 1)] {
        let mut child = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "confirmed_history_http", "--nocapture"])
            .env("OVERLAY_TEST_A", a.address().to_string())
            .env("OVERLAY_TEST_DIR", dir)
            .env("OVERLAY_TEST_PHASE", phase)
            .spawn()
            .unwrap();
        for _ in 0..n {
            assert!(a.serve_one(Duration::from_secs(8)).unwrap());
        }
        assert!(child.wait().unwrap().success());
        println!(
            "publisher PID={} {phase} total requests={n}",
            std::process::id()
        );
    }
    fs::remove_file(dir.join(tx)).unwrap();
    fs::remove_dir(dir).unwrap();
}
