//! One transition of the Lobby guest. Only the Plan 9 host supplies the private
//! snapshot and mount grant. The request fid sees just the reply.
use super::{AppError, create_invite, lower_hex};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Serialize, Deserialize)]
struct State {
    #[serde(default)]
    sequence: u64,
    tables: Vec<Table>,
}

#[derive(Serialize, Deserialize)]
struct Table {
    table: String,
    creator: u64,
    terms: Value,
    poker_wasm_sha256: String,
    closed: bool,
    members: Vec<Member>,
}

#[derive(Serialize, Deserialize)]
struct Member {
    caller: u64,
    identity_key: String,
    rendezvous_ref: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Admission {
    table: String,
    identity_key: String,
    rendezvous_ref: String,
}

#[derive(Deserialize)]
struct Grant {
    caller: u64,
    create: bool,
    admission: Option<Admission>,
}

impl Table {
    fn seats(&self) -> usize {
        self.terms["seat_order"].as_array().unwrap().len()
    }

    fn public(&self, source: &str) -> Value {
        json!({"source": source, "table": self.table, "seats": self.seats(),
            "game": self.terms["rules"]["game"], "registered": self.members.len(),
            "allow_viewers": self.terms["allow_viewers"].as_bool().unwrap_or(false)})
    }

    fn apply(
        &mut self,
        op: &str,
        grant: &Grant,
        source: &str,
        pin: &str,
    ) -> Result<Value, AppError> {
        let caller = grant.caller;
        let own = self.members.iter().position(|m| m.caller == caller);
        let full = self.members.len() == self.seats();
        if self.closed && !matches!(op, "handoff" | "enter") {
            return Err(AppError::request("table withdrawn"));
        }
        match op {
            "status" => {}
            "enter" if full && own.is_some() && self.poker_wasm_sha256 == pin => {}
            "close" if self.creator == caller => {
                self.closed = true;
                return Ok(json!({"closed":true}));
            }
            "join" if self.poker_wasm_sha256 == pin => {
                let a = grant
                    .admission
                    .as_ref()
                    .filter(|a| a.table == self.table)
                    .ok_or_else(|| AppError::request("table admission required"))?;
                let key = &a.identity_key;
                if !matches!(key.get(..2), Some("02" | "03"))
                    || key.len() != 66
                    || !key
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
                    || !(1..=256).contains(&a.rendezvous_ref.len())
                    || !a
                        .rendezvous_ref
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b".:_-".contains(&b))
                {
                    return Err(AppError::request("invalid candidate reference"));
                }
                if let Some(i) = own {
                    let m = &self.members[i];
                    if m.identity_key != *key || m.rendezvous_ref != a.rendezvous_ref {
                        return Err(AppError::request("changed registration"));
                    }
                } else {
                    if full
                        || self
                            .members
                            .iter()
                            .any(|m| m.identity_key == *key || m.rendezvous_ref == a.rendezvous_ref)
                    {
                        return Err(AppError::request("registration unavailable"));
                    }
                    self.members.push(Member {
                        caller,
                        identity_key: a.identity_key.clone(),
                        rendezvous_ref: a.rendezvous_ref.clone(),
                    });
                }
            }
            "leave" if !full => {
                self.members
                    .remove(own.ok_or_else(|| AppError::request("no registration"))?);
            }
            "handoff" if full && own.is_some() && self.poker_wasm_sha256 == pin => {
                let candidates: Vec<_> = self.members.iter().enumerate().map(|(seat,m)|
                    json!({"seat":seat,"identity_key":m.identity_key,"rendezvous_ref":m.rendezvous_ref})).collect();
                return Ok(
                    json!({"source":source,"table":self.table,"terms":self.terms,
                    "poker_wasm_sha256":pin,"self_seat":own,"candidates":candidates}),
                );
            }
            _ => {
                return Err(AppError::request(
                    "operation unavailable for this table or grant",
                ));
            }
        }
        Ok(self.public(source))
    }
}

pub(super) fn run(
    input: Value,
    host: impl FnOnce(&Value) -> Result<Value, AppError>,
) -> Result<Value, AppError> {
    let invalid = || AppError::host("invalid private Room context");
    let source = lower_hex(&input["source"], 32).ok_or_else(invalid)?;
    let pin = lower_hex(&input["poker_wasm_sha256"], 64).ok_or_else(invalid)?;
    let grant: Grant = serde_json::from_value(input["grant"].clone()).map_err(|_| invalid())?;
    let mut state: State = serde_json::from_value(input["state"].clone()).map_err(|_| invalid())?;
    let request = &input["request"];
    let mut submit = Value::Null;
    let reply = match request["operation"].as_str() {
        Some("join") if super::has_fields(request, &["operation"]) => {
            submit = super::match_input::candidate(&input["records"], pin)?;
            json!({"table":submit["table"],"registered":2})
        }
        Some("catalog") if super::has_fields(request, &["operation"]) => {
            let mut tables = vec![];
            if !input["records"].is_null() {
                let matched = super::match_input::candidate(&input["records"], pin)?;
                tables.push(
                    json!({"table":matched["table"],"rules":matched["terms"]["rules"],
                    "seats":2,"registered":2,"matched":true,"owned":false}),
                );
            }
            for table in state.tables.iter().filter(|t| !t.closed) {
                tables.push(json!({"table":table.table,"rules":table.terms["rules"],"seats":table.seats(),
                    "registered":table.members.len(),"owned":table.creator==grant.caller,"matched":false}));
            }
            json!({"tables":tables,"version":env!("CARGO_PKG_VERSION"),"build":&pin[..8],
                "can_publish":grant.create && !input["records"].is_null() && state.tables.len()<3})
        }
        // New local listings inherit the selected v1 plan and its actual
        // blinds. Never reuse the match's seats, references or private code.
        #[cfg(target_arch = "wasm32")]
        Some("publish") if grant.create && super::has_fields(request, &["operation", "seats"]) => {
            let seats = super::seat_count(&request["seats"]).ok_or_else(invalid)?;
            if !matches!(seats, 2 | 6) || state.tables.len() >= 3 {
                return Err(AppError::request("listing unavailable"));
            }
            let mut terms = super::match_input::candidate(&input["records"], pin)?["terms"].take();
            terms["seat_order"] = json!((0..seats).collect::<Vec<_>>());
            terms["room_code"] = json!(
                wasip2::random::random::get_random_bytes(16)
                    .iter()
                    .map(|v| format!("{v:02x}"))
                    .collect::<String>()
            );
            super::public_plan(&terms).ok_or_else(invalid)?;
            state.sequence = state.sequence.checked_add(1).ok_or_else(invalid)?;
            let table = Table {
                table: format!("{}-{}", source, state.sequence),
                creator: grant.caller,
                terms,
                poker_wasm_sha256: pin.to_owned(),
                closed: false,
                members: vec![],
            };
            let public = table.public(source);
            state.tables.push(table);
            public
        }
        Some("list") if super::has_fields(request, &["operation"]) => {
            let tables: Vec<_> = state
                .tables
                .iter()
                .filter(|t| !t.closed)
                .map(|t| t.public(source))
                .collect();
            json!({"tables":tables})
        }
        Some("create") if grant.create => {
            // Reserve space in the 16 KiB guest response for a full six-seat
            // handoff in addition to all three worst-case table snapshots.
            if state.tables.len() >= 3 {
                return Err(AppError::request("local Room snapshot full"));
            }
            let mut plan = request.clone();
            plan["operation"] = json!("create-invite");
            let result = create_invite(&plan, host)?;
            state.sequence = state.sequence.checked_add(1).ok_or_else(invalid)?;
            let table = Table {
                table: format!("{}-{}", source, state.sequence),
                creator: grant.caller,
                terms: result["terms"].clone(),
                poker_wasm_sha256: pin.to_owned(),
                closed: false,
                members: vec![],
            };
            let public = table.public(source);
            state.tables.push(table);
            public
        }
        Some(op) if super::has_fields(request, &["operation", "table"]) => {
            let table = state
                .tables
                .iter_mut()
                .find(|t| request["table"] == t.table)
                .ok_or_else(|| AppError::request("table unavailable"))?;
            let reply = table.apply(op, &grant, source, pin)?;
            if matches!(op, "join" | "enter") && table.members.len() == table.seats() {
                submit = table.apply("handoff", &grant, source, pin)?;
            }
            reply
        }
        _ => return Err(AppError::request("invalid lobby request or missing grant")),
    };
    // Once withdrawn, incomplete tables can never deliver a handoff.
    state
        .tables
        .retain(|t| !t.closed || t.members.len() == t.seats());
    Ok(json!({"state":state,"reply":reply,"submit":submit}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn full_snapshot_fits_guest_and_rejects_wrong_pins() {
        let source = "a".repeat(32);
        let pin = "f".repeat(64);
        let mut input = json!({"source":source,"poker_wasm_sha256":pin,
            "state":{"tables":[]},"grant":{"caller":1,"create":true}});
        for n in 1..=3 {
            input["request"] = json!({"operation":"create","seats":6,"allow_viewers":true,
                "checkpoint_height":1800000,"checkpoint_hash":"ab".repeat(32),"manifest_sha256":"cd".repeat(32)});
            let mut plan = super::super::tests::plan();
            plan["seat_order"] = json!([0, 1, 2, 3, 4, 5]);
            plan["allow_viewers"] = json!(true);
            let created = run(input.clone(), |_| {
                Ok(json!({"status":"invitation_created","terms":plan}))
            })
            .unwrap();
            let table = created["reply"]["table"].clone();
            input["state"] = created["state"].clone();
            for i in 0..6 {
                input["request"] = json!({"operation":"join","table":table});
                input["grant"] = json!({"caller":u64::MAX-i as u64,"create":true,"admission":{
                    "table":table,"identity_key":format!("02{i:064x}"),
                    "rendezvous_ref":format!("{n}{i}{}","r".repeat(254))}});
                let result = run(input.clone(), |_| unreachable!()).unwrap();
                input["state"] = result["state"].clone();
            }
        }
        input["request"]["operation"] = json!("handoff");
        let result = run(input.clone(), |_| unreachable!()).unwrap();
        assert!(serde_json::to_vec(&result).unwrap().len() <= 16 * 1024);
        assert_eq!(result["reply"]["candidates"].as_array().unwrap().len(), 6);
        input["poker_wasm_sha256"] = json!("b".repeat(64));
        assert!(run(input, |_| unreachable!()).is_err());
    }
}
