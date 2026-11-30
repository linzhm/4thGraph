package main

import (
	"encoding/binary"

	"github.com/consensys/gnark/frontend"
)

// FIPS 180-4 sections 4.2.2, 5.3.3 and 6.2.2. All rotation indexes below
// refer to little-endian bits inside a 32-bit word; message words are big endian.
var roundK = [64]uint32{
	0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
	0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
	0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
	0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
	0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
	0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
	0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
	0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
}
var initialSHAState = [8]uint32{0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19}

type shaWord struct {
	bits  [32]frontend.Variable
	value frontend.Variable
}

// The callers pass sums of at most seven u32 values (35 bits), safely below Fr.
func lowWord(api frontend.API, sum frontend.Variable, width int) shaWord {
	bits := api.ToBinary(sum, width)
	return shaWord{bits: [32]frontend.Variable(bits[:32]), value: api.FromBinary(bits[:32]...)}
}

func sigma(api frontend.API, w shaWord, first, second, third int, shift bool) frontend.Variable {
	var result [32]frontend.Variable
	for i := range result {
		var z frontend.Variable = 0
		if !shift || i+third < 32 {
			z = w.bits[(i+third)%32]
		}
		result[i] = api.Xor(api.Xor(w.bits[(i+first)%32], w.bits[(i+second)%32]), z)
	}
	return api.FromBinary(result[:]...)
}

// Each Select has a boolean selector and two constrained boolean choices.
// Hence each output bit is boolean. Mark that fact to avoid a redundant gate
// when the SDK packs these bits back into a word.
func chMaj(api frontend.API, s [8]shaWord) (frontend.Variable, frontend.Variable) {
	var choice, majority [32]frontend.Variable
	for i := range choice {
		a, b, c := s[0].bits[i], s[1].bits[i], s[2].bits[i]
		choice[i] = api.Select(s[4].bits[i], s[5].bits[i], s[6].bits[i])
		majority[i] = api.Select(api.Xor(a, b), c, a)
		api.Compiler().MarkBoolean(choice[i])
		api.Compiler().MarkBoolean(majority[i])
	}
	return api.FromBinary(choice[:]...), api.FromBinary(majority[:]...)
}

func shaCompress(api frontend.API, state [8]shaWord, block []frontend.Variable) [8]shaWord {
	var schedule [64]shaWord
	for i := 0; i < 16; i++ {
		var bits [32]frontend.Variable
		for j := 0; j < 4; j++ {
			copy(bits[8*j:], api.ToBinary(block[4*i+3-j], 8))
		}
		schedule[i] = shaWord{bits: bits, value: api.FromBinary(bits[:]...)}
	}
	for i := 16; i < 64; i++ {
		s0 := sigma(api, schedule[i-15], 7, 18, 3, true)
		s1 := sigma(api, schedule[i-2], 17, 19, 10, true)
		schedule[i] = lowWord(api, api.Add(schedule[i-16].value, s0, schedule[i-7].value, s1), 34)
	}
	s := state
	for i := 0; i < 64; i++ {
		ch, maj := chMaj(api, s)
		big1 := sigma(api, s[4], 6, 11, 25, false)
		big0 := sigma(api, s[0], 2, 13, 22, false)
		t1 := api.Add(s[7].value, big1, ch, roundK[i], schedule[i].value)
		a := lowWord(api, api.Add(t1, big0, maj), 35)
		e := lowWord(api, api.Add(t1, s[3].value), 35)
		s = [8]shaWord{a, s[0], s[1], s[2], e, s[4], s[5], s[6]}
	}
	for i := range state {
		state[i] = lowWord(api, api.Add(s[i].value, state[i].value), 33)
	}
	return state
}

func singleSHA256(api frontend.API, data []frontend.Variable) []frontend.Variable {
	blocks := (len(data) + 9 + 63) / 64
	padded := make([]frontend.Variable, blocks*64)
	for i := range padded {
		padded[i] = 0
	}
	copy(padded, data)
	padded[len(data)] = 0x80
	var length [8]byte
	binary.BigEndian.PutUint64(length[:], uint64(len(data))*8)
	for i, v := range length {
		padded[len(padded)-8+i] = v
	}
	var state [8]shaWord
	for i, v := range initialSHAState {
		state[i] = lowWord(api, v, 32)
	}
	for i := 0; i < blocks; i++ {
		state = shaCompress(api, state, padded[i*64:(i+1)*64])
	}
	out := make([]frontend.Variable, 32)
	for i, w := range state {
		for j := 0; j < 4; j++ {
			out[i*4+3-j] = api.FromBinary(w.bits[8*j : 8*j+8]...)
		}
	}
	return out
}

// This returns digest bytes in Bitcoin outpoint wire order.
func digest256(api frontend.API, data []frontend.Variable) []frontend.Variable {
	return singleSHA256(api, singleSHA256(api, data))
}
