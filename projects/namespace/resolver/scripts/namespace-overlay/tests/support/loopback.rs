use super::*;
use bsv_overlay_host::{
    archive::{Anchor, AnchorPeer},
    AdmissionError,
};
use std::net::SocketAddr;
const T: &str = "tm_large";
const H: u32 = 106;
struct Client(SocketAddr, u32);
impl Client {
    fn query(&self, path: &str, q: Value) -> Value {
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
                &q.to_string(),
                "-H",
                "X-BSV-Topic: tm_large",
                &format!("http://{}{}", self.0, path),
            ])
            .output()
            .unwrap();
        assert!(out.status.success());
        serde_json::from_slice(&out.stdout).unwrap()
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
        self.1
    }
    fn tip_anchor_request(&self, t: &str) -> Result<(String, u32, [u8; 32]), AdmissionError> {
        let r = self.query("/requestTopicAnchorTip", json!({}));
        assert_eq!(r["topic"], t);
        Ok((
            t.into(),
            serde_json::from_value(r["blockHeight"].clone()).unwrap(),
            hash(&r["tac"]),
        ))
    }
    fn height_range_request(&self, t: &str, l: u32, h: u32) -> Result<Vec<Anchor>, AdmissionError> {
        let r = self.query(
            "/requestTopicAnchorRange",
            json!({"fromHeight":l,"toHeight":h}),
        );
        assert_eq!(r["topic"], t);
        Ok(r["anchors"]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| Anchor {
                topic: a["topic"].as_str().unwrap().into(),
                height: serde_json::from_value(a["blockHeight"].clone()).unwrap(),
                hash: hash(&a["blockHash"]),
                basm: hash(&a["basmRoot"]),
                tac: hash(&a["tac"]),
                count: serde_json::from_value(a["admittedCount"].clone()).unwrap(),
            })
            .collect())
    }
    fn admitted_list_request(
        &self,
        t: &str,
        h: u32,
    ) -> Result<Vec<(u32, [u8; 32])>, AdmissionError> {
        let r = self.query("/requestAdmittedList", json!({"blockHeight":h}));
        assert_eq!(r["topic"], t);
        assert_eq!(r["blockHeight"], h);
        Ok(r["admitted"]
            .as_array()
            .unwrap()
            .iter()
            .map(|a| {
                (
                    serde_json::from_value(a["blockIndex"].clone()).unwrap(),
                    hash(&a["txid"]),
                )
            })
            .collect())
    }
}
pub fn receive(
    b: &LocalServer,
    addr: SocketAddr,
    warm: bool,
    tx: &str,
    view: AcceptedView,
    start: u32,
) {
    let c = Client(addr, start);
    let got = b
        .reconcile_one(T, start, &c, |id| {
            assert!(!warm);
            let proof = c.query(
                "/requestCompoundMerklePath",
                json!({"blockHeight":H,"txids":[tx]}),
            );
            assert_eq!(proof["topic"], T);
            assert_eq!(proof["blockHeight"], H);
            assert_eq!(proof["txids"], json!([hex::encode(id)]));
            let raw = c.query(
                "/requestRawTransactions",
                json!({"txids":[hex::encode(id)]}),
            );
            assert_eq!(raw["transactions"][0]["txid"], tx);
            let r = c.query(
                "/lookup",
                json!({"service":"ls_large","query":{"txid":hex::encode(id),"outputIndex":1}}),
            );
            assert_eq!(r["type"], "output-list");
            assert_eq!(r["outputs"][0]["outputIndex"], 1);
            let beef: Vec<u8> = serde_json::from_value(r["outputs"][0]["beef"].clone()).unwrap();
            let (events, h, path) =
                namespace_reference::beef::verify_with_path(view, &beef, None).unwrap();
            assert_eq!(h, H);
            assert_eq!(hex::encode(path), proof["merklePath"]);
            assert_eq!(
                events.last().unwrap().transaction_hex,
                raw["transactions"][0]["rawTx"]
            );
            Ok(beef)
        })
        .unwrap();
    assert_eq!(got.map(hex::encode).as_deref(), (!warm).then_some(tx));
    let blocks = b.topic_blocks(T, start).unwrap();
    let tac = hex::encode(blocks[&H].tac.unwrap());
    assert_eq!(
        tac,
        if start == 105 {
            "549fdd367f694b19714db42707b311db762ede069027fd45e623dde394859b23"
        } else {
            "fc4f507bd358bba4615ed68d680cee88fc94d67f22fdee3406a7efc58e121707"
        }
    );
    assert!(b
        .topic_blocks("tm_confirmed_archive", start)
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
    phases(a, dir, H);
    fs::remove_file(dir.join(tx)).unwrap();
    fs::remove_dir(dir).unwrap();
}
pub fn phases(a: &LocalServer, dir: &std::path::Path, start: u32) {
    for (phase, n) in [("cold", 6), ("restart", 1)] {
        let mut child = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "confirmed_history_http", "--nocapture"])
            .env("OVERLAY_TEST_A", a.address().to_string())
            .env("OVERLAY_TEST_DIR", dir)
            .env("OVERLAY_TEST_PHASE", phase)
            .env("OVERLAY_TEST_START", start.to_string())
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
}
