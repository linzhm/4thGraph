package main

import (
	"fmt"

	"github.com/consensys/gnark/frontend"
	"github.com/consensys/gnark/std/algebra"
	bw "github.com/consensys/gnark/std/algebra/emulated/sw_bw6761"
	bls "github.com/consensys/gnark/std/algebra/native/sw_bls12377"
	"github.com/consensys/gnark/std/math/emulated"
	rec "github.com/consensys/gnark/std/recursion/groth16"
)

// The private statements must be the exact public field elements of the
// verified inner proofs. Every component fits in 128 bits in BOTH fields.
func authWitness[F emulated.FieldParams](api frontend.API, pi []frontend.Variable) (rec.Witness[F], error) {
	field, err := emulated.NewField[F](api)
	if err != nil {
		return rec.Witness[F]{}, err
	}
	out := rec.Witness[F]{Public: make([]emulated.Element[F], len(pi))}
	limbs, limbBits := emulated.GetEffectiveFieldParams[F](api.Compiler().Field())
	for i, x := range pi {
		bits := api.ToBinary(x, 128)
		// The commitment transcript serializes scalars at the inner field's
		// full width, even when the matching statement is bounded to 128 bits.
		for len(bits) < int(limbs*limbBits) {
			bits = append(bits, 0)
		}
		out.Public[i] = *field.FromBits(bits...)
	}
	return out, nil
}

type auth377Proof = rec.Proof[bls.G1Affine, bls.G2Affine]
type auth377VK = rec.VerifyingKey[bls.G1Affine, bls.G2Affine, bls.GT]
type authBWProof = rec.Proof[bw.G1Affine, bw.G2Affine]
type authBWVK = rec.VerifyingKey[bw.G1Affine, bw.G2Affine, bw.GTEl]

func authVerify[F emulated.FieldParams, P algebra.G1ElementT, Q algebra.G2ElementT, T algebra.GtElementT](
	api frontend.API, key rec.VerifyingKey[P, Q, T], proof rec.Proof[P, Q], pi []frontend.Variable) error {
	v, err := rec.NewVerifier[F, P, Q, T](api)
	if err != nil {
		return err
	}
	w, err := authWitness[F](api, pi)
	if err != nil {
		return err
	}
	return v.AssertProof(key, proof, w, rec.WithSubgroupCheck())
}

// 4 domain elements (anchor,asset) + 10 output elements (see LocalCircuit).
// The caller chooses the actual successor index and the whole tuple must match.
type authPublic struct {
	PI [14]frontend.Variable `gnark:",public"`
}

func projectAuthOutput(api frontend.API, local [localWidth]frontend.Variable, cold authPublic) {
	wireEqual(api, cold.PI[:4], local[:4])
	slot := cold.PI[6] // target vout
	api.AssertIsBoolean(slot)
	for i := 0; i < 10; i++ {
		api.AssertIsEqual(cold.PI[4+i], api.Select(slot, local[44+i], local[34+i]))
	}
}

type authLocal struct {
	Proof auth377Proof
	PI    [localWidth]frontend.Variable
}

type authMerge struct {
	Claim               authPublic
	MintA, MintB, Merge authLocal
	MintKey, MergeKey   auth377VK `gnark:"-"`
}

func (c *authMerge) Define(api frontend.API) error {
	for _, parent := range []*authLocal{&c.MintA, &c.MintB} {
		if err := authVerify[bls.ScalarField](api, c.MintKey, parent.Proof, parent.PI[:]); err != nil {
			return err
		}
		wireEqual(api, parent.PI[:4], c.Merge.PI[:4])
	}
	if err := authVerify[bls.ScalarField](api, c.MergeKey, c.Merge.Proof, c.Merge.PI[:]); err != nil {
		return err
	}
	// Independent mint invocations spend different issuance coupons from the
	// approved anchor; their authorization is proved by the mint relation.
	api.AssertIsEqual(c.MintA.PI[6], 0)
	api.AssertIsEqual(c.MintB.PI[6], 1)
	wireEqual(api, c.MintA.PI[4:6], c.Merge.PI[:2])
	wireEqual(api, c.MintB.PI[4:6], c.Merge.PI[:2])
	wireEqual(api, c.MintA.PI[34:44], c.Merge.PI[4:14])
	wireEqual(api, c.MintB.PI[34:44], c.Merge.PI[14:24])
	// The third merge input is the independently bound ordinary fee. The
	// local VK verifies its exact native lock and ALL signature.
	api.AssertIsEqual(c.Merge.PI[30], 0) // kind
	api.AssertIsEqual(c.Merge.PI[28], 0) // token quantity
	projectAuthOutput(api, c.Merge.PI, c.Claim)
	return nil
}

// The previous PROOF and its public state are private witnesses for the next
// authenticated step. The previous VK is a circuit constant at this depth.
type authNext struct {
	Claim         authPublic
	ParentPI      [14]frontend.Variable
	ParentProof   authBWProof
	Next          authLocal
	ParentKey     authBWVK          `gnark:"-"`
	PairConstants authPairConstants `gnark:"-"`
	NextKey       auth377VK         `gnark:"-"`
}

func (c *authNext) Define(api frontend.API) error {
	var err error
	if len(c.ParentKey.CommitmentKeys) == 0 {
		err = authPlainPair(api, c.ParentKey, c.ParentProof, c.ParentPI[:], c.PairConstants)
	} else {
		err = authVerify[bw.ScalarField](api, c.ParentKey, c.ParentProof, c.ParentPI[:])
	}
	if err != nil {
		return fmt.Errorf("merged history verification: %w", err)
	}
	if err := authVerify[bls.ScalarField](api, c.NextKey, c.Next.Proof, c.Next.PI[:]); err != nil {
		return err
	}
	wireEqual(api, c.ParentPI[:4], c.Next.PI[:4])
	wireEqual(api, c.ParentPI[4:], c.Next.PI[4:14])
	projectAuthOutput(api, c.Next.PI, c.Claim)
	return nil
}
