use axum::{Router, response::Html, routing::get};
use fourthgraph_namespace_app::PAGE;

#[tokio::main(flavor = "current_thread")]
async fn main() -> std::io::Result<()> {
    let port = std::env::args()
        .nth(1)
        .unwrap_or_else(|| "0".into())
        .parse::<u16>()
        .expect("use a port number or 0 for automatic selection");
    let listener = tokio::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, port)).await?;
    let path = "/apps/namespace/";
    let app = Router::new().route(path, get(|| async { Html(PAGE) }));
    println!("http://{}{path}", listener.local_addr()?);
    axum::serve(listener, app).await
}
