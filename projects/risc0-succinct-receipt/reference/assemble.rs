// Use the pinned Rust compiler's integrated assembler on macOS.
#![feature(no_core, rustc_attrs)]
#![allow(internal_features)]
#![no_core]

#[rustc_builtin_macro]
macro_rules! global_asm { () => {} }
#[rustc_builtin_macro]
macro_rules! include_str { () => {} }

global_asm!(include_str!("guest.S"));
