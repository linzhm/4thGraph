#pragma once

#include <arm_neon.h>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace risc0::circuit::rv32im_v2_neon {

// Four canonical RISC Zero Montgomery representatives, one LDE point per lane.
class Fp {
  static constexpr uint32_t mu = 0x88000001;
  static constexpr uint32_t r2 = 1172168163;

  static constexpr uint32_t encode(uint32_t n) {
    uint64_t product = uint64_t(n) * r2;
    uint32_t low = 0u - uint32_t(product);
    uint32_t reduced = (product + uint64_t(mu * low) * P) >> 32;
    return reduced >= P ? reduced - P : reduced;
  }

  uint32x4_t lanes;
  explicit Fp(uint32x4_t raw) : lanes(raw) {}

public:
  static constexpr uint32_t P = 0x78000001;

  constexpr Fp(uint32_t n = 0) : lanes{encode(n), encode(n), encode(n), encode(n)} {}

  static Fp broadcast_raw(uint32_t value) { return Fp(vdupq_n_u32(value)); }
  static Fp invalid() { return broadcast_raw(0xffffffff); }

  static Fp load_raw(const void* src) {
    uint32x4_t values;
    std::memcpy(&values, src, sizeof(values));
    return Fp(values);
  }

  void store_raw(uint32_t* dest) const { vst1q_u32(dest, lanes); }

  Fp operator+(Fp rhs) const {
    uint32x4_t sum = vaddq_u32(lanes, rhs.lanes);
    return Fp(vminq_u32(sum, vsubq_u32(sum, vdupq_n_u32(P))));
  }

  Fp operator-(Fp rhs) const {
    uint32x4_t diff = vsubq_u32(lanes, rhs.lanes);
    return Fp(vminq_u32(diff, vaddq_u32(diff, vdupq_n_u32(P))));
  }

  Fp operator-() const { return Fp() - *this; }

  Fp operator*(Fp rhs) const {
    int32x4_t a = vreinterpretq_s32_u32(lanes);
    int32x4_t b = vreinterpretq_s32_u32(rhs.lanes);
    int32x4_t prime = vdupq_n_s32(P);
    // q = ab * P^(-1) modulo 2^32, interpreted as signed. Subtracting qP
    // from ab gives a multiple of 2^32. The doubled high halves have the
    // same discarded bits, so the halving subtraction is exact.
    int32x4_t q = vreinterpretq_s32_u32(vmulq_u32(vmulq_u32(lanes, rhs.lanes), vdupq_n_u32(mu)));
    int32x4_t reduced = vhsubq_s32(vqdmulhq_s32(a, b), vqdmulhq_s32(q, prime));
    uint32x4_t raw = vreinterpretq_u32_s32(reduced);
    return Fp(vminq_u32(raw, vaddq_u32(raw, vdupq_n_u32(P))));
  }

  Fp& operator+=(Fp rhs) { return *this = *this + rhs; }
  Fp& operator-=(Fp rhs) { return *this = *this - rhs; }
  Fp& operator*=(Fp rhs) { return *this = *this * rhs; }
  bool operator==(Fp rhs) const { return vminvq_u32(vceqq_u32(lanes, rhs.lanes)) != 0; }
  bool operator!=(Fp rhs) const { return !(*this == rhs); }
};

static_assert(sizeof(Fp) == 4 * sizeof(uint32_t));

inline Fp load_trace(const void* base, size_t group) {
  return Fp::load_raw(static_cast<const unsigned char*>(base) + group * sizeof(Fp));
}

} // namespace risc0::circuit::rv32im_v2_neon
