using Workerd = import "/workerd/workerd.capnp";
const config :Workerd.Config = (services = [(name = "oracle", worker = (
 modules = [(name = "test", esModule = embed "settle_header.mjs")],
 compatibilityDate = "2026-11-01", compatibilityFlags = ["webcrypto_modern_algorithms"]
))]);
