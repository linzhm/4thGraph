#include "neon_fpext.h"

#include <vector>

namespace risc0::circuit::rv32im_v2_neon {
FpExt poly_fp(size_t cycle, size_t steps, FpExt* poly_mix, Fp** args);

struct Inputs {
  const uint32_t* accum;
  const uint32_t* data;
  const uint32_t* global;
  const uint32_t* mix;
  const uint32_t* poly_mix;
  const uint32_t* inverse_vanishing;
  size_t domain;
  size_t global_size;
  size_t mix_size;
  size_t poly_mix_size;
};

extern "C" void poker_rv32im_eval_neon(const Inputs* input,
                                      size_t first_group,
                                      size_t group_count,
                                      uint32_t* const* check) noexcept {
  std::vector<Fp> global(input->global_size);
  std::vector<Fp> mix(input->mix_size);
  std::vector<FpExt> poly_mix(input->poly_mix_size);
  for (size_t i = 0; i < global.size(); ++i) {
    global[i] = Fp::broadcast_raw(input->global[i]);
  }
  for (size_t i = 0; i < mix.size(); ++i) {
    mix[i] = Fp::broadcast_raw(input->mix[i]);
  }
  for (size_t i = 0; i < poly_mix.size(); ++i) {
    for (size_t j = 0; j < 4; ++j) {
      poly_mix[i].elems[j] = Fp::broadcast_raw(input->poly_mix[i * 4 + j]);
    }
  }
  // Only generated load_trace (byte copies) accesses the first two bases.
  // The last two arrays and scratch arrays are native packed objects.
  Fp* args[] = {
      reinterpret_cast<Fp*>(const_cast<uint32_t*>(input->accum)),
      reinterpret_cast<Fp*>(const_cast<uint32_t*>(input->data)),
      global.data(),
      mix.data(),
  };
  const Fp divide = Fp::load_raw(input->inverse_vanishing);
  for (size_t i = 0; i < group_count; ++i) {
    const FpExt check_values = poly_fp(first_group + i, input->domain / 4, poly_mix.data(), args) * divide;
    for (size_t coefficient = 0; coefficient < 4; ++coefficient) {
      check_values.elems[coefficient].store_raw(check[coefficient] + i * 4);
    }
  }
}

} // namespace risc0::circuit::rv32im_v2_neon
