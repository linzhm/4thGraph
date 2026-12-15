//! Local test orchestration. Stdin coordinates test stages only.
use bsv_overlay_host::Host;
use namespace_overlay_local::Namespace;
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
    sync::Arc,
    thread,
    time::{Duration, Instant},
};
fn start() -> (Arc<Namespace>, String) {
    let m = Arc::new(Namespace::new(
        serde_json::from_slice(&fs::read("answers/heads.json").unwrap()).unwrap(),
    ));
    let mut host = Host::default();
    host.register(m.clone()).unwrap();
    let server = host.bind().unwrap();
    let url = format!("http://{}", server.address());
    thread::spawn(move || loop {
        server.serve_one(Duration::from_secs(1)).unwrap();
    });
    (m, url)
}
fn main() -> std::io::Result<()> {
    let (a, first) = start();
    let (b, second) = start();
    let old = fs::read("answers/old.json")?;
    let current = fs::read("answers/proof.json")?;
    let mut child = Command::new(std::env::var("NS_LINUX_CLIENT").unwrap())
        .env("NS_LOOPBACK", first)
        .env("NS_SECOND", second)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let mut input = child.stdin.take().unwrap();
    let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
    for (stage, view, a_new, b_new, ac, bc) in [
        ("cold", 0, false, false, [1, 478], [0, 0]),
        ("hot", 0, false, false, [0, 0], [0, 0]),
        ("stale", 1, false, false, [1, 478], [0, 0]),
        ("replay", 1, false, false, [0, 0], [0, 0]),
        ("refresh", 1, false, true, [1, 478], [1, 532]),
        ("warm", 1, false, true, [0, 0], [0, 0]),
        ("recover", 1, true, true, [1, 532], [0, 0]),
        ("compare", 1, true, true, [0, 0], [1, 0]),
        ("lease", 1, true, true, [1, 0], [0, 0]),
    ] {
        a.select(view, if a_new { &current } else { &old });
        b.select(view, if b_new { &current } else { &old });
        let start = Instant::now();
        writeln!(input, "{stage}")?;
        let line = lines.next().expect("missing resolver result")?;
        assert_eq!(a.counts(), ac);
        assert_eq!(b.counts(), bc);
        println!("{line} A={ac:?} B={bc:?} elapsed={:?}", start.elapsed());
    }
    assert!(child.wait()?.success());
    Ok(())
}
