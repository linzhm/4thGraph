use fourthgraph_application::{input_range, reply_range, Application, Error, Mode, LIMIT};
use serde_json::Value;
fn data() -> Value {
    serde_json::from_str(include_str!("../../vectors.json")).unwrap()
}
fn select<'a>(c: &Value, wasm: &'a [u8]) -> Result<Application<'a>, Error> {
    Application::verify(
        c["manifest"].as_str().unwrap().as_bytes(),
        c["approved"].as_str().unwrap(),
        c["component"].as_str().unwrap(),
        wasm,
    )
}
#[test]
fn shared_cases() {
    let doc = data();
    for c in doc["cases"].as_array().unwrap() {
        let wasm = hex::decode(
            doc["modules"][c["module"].as_str().unwrap()]
                .as_str()
                .unwrap(),
        )
        .unwrap();
        let result = (|| {
            let app = select(c, &wasm)?;
            assert_eq!(app.wasm(), wasm);
            let mode = match c["mode"].as_str().unwrap() {
                "ordinary" => Mode::Ordinary,
                "session" => Mode::Session,
                "compute" => Mode::Compute,
                _ => panic!(),
            };
            let call = app.bind(c["entry"].as_str().unwrap(), mode)?;
            let input = c["input"].as_str().unwrap();
            call.check_frame(
                c["target"][0].as_str().unwrap(),
                c["target"][1].as_str().unwrap(),
                input.len(),
                |name| c["readers"].as_array().unwrap().iter().any(|r| r == name),
            )?;
            assert_eq!(serde_json::json!(call.requirements()), c["requirements"]);
            let mut memory = [0u8; 32];
            let range = input_range(8, input.len(), memory.len())?;
            memory[range].copy_from_slice(input.as_bytes());
            assert_eq!(
                &memory[reply_range((8 << 32) | input.len() as u64, memory.len())?],
                c["output"].as_str().unwrap().as_bytes()
            );
            Ok::<_, Error>(())
        })();
        assert_eq!(
            result.err().map(|e| format!("{e:?}")).as_deref(),
            c["error"].as_str(),
            "{}",
            c["id"]
        );
    }
}
#[test]
fn live_readers_are_checked_again() {
    let doc = data();
    let c = doc["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == "fixed")
        .unwrap();
    let wasm = hex::decode(doc["modules"]["pure"].as_str().unwrap()).unwrap();
    let app = select(c, &wasm).unwrap();
    let ordinary = app.bind("echo", Mode::Ordinary).unwrap();
    ordinary
        .check_frame("a", "echo", 1, |n| n == "delivery")
        .unwrap();
    assert_eq!(
        ordinary.check_frame("a", "echo", 1, |_| false),
        Err(Error::Resource)
    );
    let private = app.bind("echo", Mode::Compute).unwrap();
    private.check_frame("a", "echo", 1, |_| panic!()).unwrap();
    assert_eq!(private.requirements(), ["delivery"]);
    assert!(private.check_frame("a", "echo", 0, |_| true).is_err());
}
#[test]
fn transfer_bounds() {
    assert!(input_range(0, 1, 8).is_err());
    assert!(input_range(1, LIMIT + 1, LIMIT + 2).is_err());
    assert!(reply_range(0, 8).is_err());
    assert!(reply_range(u64::MAX, 8).is_err());
    assert!(reply_range((7 << 32) | 2, 8).is_err());
    assert_eq!(reply_range((7 << 32) | 1, 8).unwrap(), 7..8);
}
