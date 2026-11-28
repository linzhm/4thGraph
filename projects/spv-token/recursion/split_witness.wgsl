// One invocation per independent SHA-256 message. Blocks in a message are chained.
// Each output block contains the 64 schedule words and all 65 working states.
@group(0) @binding(0) var<storage,read> input_words: array<u32>;
@group(0) @binding(1) var<storage,read> spans: array<vec2<u32>>;
@group(0) @binding(2) var<storage,read> constants: array<u32>;
@group(0) @binding(3) var<storage,read_write> trace: array<u32>;

fn ror(x: u32, n: u32) -> u32 { return (x >> n) | (x << (32u - n)); }

@compute @workgroup_size(1)
fn sha_trace(@builtin(global_invocation_id) id: vec3<u32>) {
    let span = spans[id.x];
    var state: array<u32, 8>;
    for (var i = 0u; i < 8u; i++) { state[i] = constants[64u + 8u*id.x + i]; }
    for (var block = span.x; block < span.y; block++) {
        let base = block * 584u;
        var w: array<u32, 64>;
        for (var i = 0u; i < 16u; i++) { w[i] = input_words[block * 16u + i]; }
        for (var i = 16u; i < 64u; i++) {
            let x = w[i-15u]; let y = w[i-2u];
            w[i] = w[i-16u] + w[i-7u] + (ror(x,7u)^ror(x,18u)^(x>>3u))
                 + (ror(y,17u)^ror(y,19u)^(y>>10u));
        }
        var v = state;
        for (var i = 0u; i < 64u; i++) {
            trace[base+i] = w[i];
            for (var j = 0u; j < 8u; j++) { trace[base+64u+8u*i+j] = v[j]; }
            let a = v[0]; let b = v[1]; let c = v[2]; let e = v[4];
            let t = v[7] + (ror(e,6u)^ror(e,11u)^ror(e,25u))
                    + ((e & v[5]) ^ ((~e) & v[6])) + constants[i] + w[i];
            let next_a = t + (ror(a,2u)^ror(a,13u)^ror(a,22u)) + ((a & b)^(a & c)^(b & c));
            v = array<u32,8>(next_a, a,b,c, t+v[3],e,v[5],v[6]);
        }
        for (var j = 0u; j < 8u; j++) {
            trace[base+576u+j] = v[j];
            state[j] += v[j];
        }
    }
}

// Each lane expands a live Circom bit wire from its packed intermediate value.
// Direct field-valued wires have descriptor zero and are filled by Python.
@group(0) @binding(0) var<storage,read> descriptors: array<u32>;
@group(0) @binding(1) var<storage,read> packed_bits: array<vec2<u32>>;
@group(0) @binding(2) var<storage,read_write> bit_wires: array<u32>;
@compute @workgroup_size(128)
fn expand_wires(@builtin(global_invocation_id) id: vec3<u32>,
                @builtin(num_workgroups) groups: vec3<u32>) {
    let index = id.x + id.y * groups.x * 128u;
    if (index >= arrayLength(&descriptors)) { return; }
    let descriptor = descriptors[index];
    if (descriptor == 0u) { bit_wires[index] = 0u; return; }
    let bit = (descriptor - 1u) & 63u;
    let word = packed_bits[(descriptor - 1u) >> 6u];
    bit_wires[index] = (word[bit >> 5u] >> (bit & 31u)) & 1u;
}
