// Public deterministic test seed only. Never use this key outside this fixture.
export default {async test(){
 const alg="ML-DSA-87", c=crypto.subtle;
 const hex=b=>Array.from(new Uint8Array(b),v=>v.toString(16).padStart(2,'0')).join('');
 const key=await c.importKey("raw-seed",new Uint8Array(32).fill(SEED),alg,true,["sign"]);
 const pk=await c.getPublicKey(key,["verify"]);
 const out={pk:hex(await c.exportKey("raw-public",pk))};
 for(const network of ["regtest","testnet"]){
 const d=await c.digest("SHA-256",new Uint8Array([...new TextEncoder().encode("HeadersOracle/v1/"+network+"\0"),...HEADER]));
 out[network]=hex(await c.sign(alg,key,d));
 }
 console.log(JSON.stringify(out));
}};
