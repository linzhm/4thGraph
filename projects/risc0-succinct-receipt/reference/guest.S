# SPDX-License-Identifier: Apache-2.0
# Neutral RV32IM guest for the RISC Zero v1 compatibility kernel.
# See the pinned upstream loop.s for the read and halt calling convention.

.section .text
.global _start
_start:
    li t0, 2                  # SOFTWARE
    li t6, 12                 # Read
    la a0, choice
    li a1, 4
    la a2, sys_read
    li a3, 0                  # STDIN
    li a4, 4
    ecall
    li t1, 4
    bne a0, t1, invalid_choice

    lw t1, choice
    beqz t1, demo
    li t2, 1
    bne t1, t2, invalid_choice
    la a4, test_journal
    la s0, test_output
    j write_journal
demo:
    la a4, demo_journal
    la s0, demo_output
write_journal:
    li t0, 2                  # SOFTWARE
    li t6, 16                 # Write
    li a0, 0
    li a1, 0
    la a2, sys_write
    li a3, 3                  # JOURNAL
    li a5, 4
    ecall
    li t0, 0                  # HALT
    li a0, 0                  # Halted(0)
    mv a1, s0
    ecall
invalid_choice:
    li t0, 0
    li a0, 256                # Halted(1)
    la a1, demo_output
    ecall

.section .data
.balign 4
choice: .word 0

.section .rodata
.balign 4
demo_journal: .ascii "demo"
test_journal: .ascii "test"
# SHA256(SHA256("risc0.Output") || SHA256(journal) || 0^32 || LE16(2)).
demo_output:
    .byte 0x5e,0x89,0x68,0xfc,0x2c,0x25,0x82,0xab,0x15,0xaf,0x4a,0x1f,0x2b,0x6c,0x57,0x66
    .byte 0xc1,0x98,0xa9,0x63,0x7e,0x90,0xa4,0x94,0x8c,0x03,0xf4,0xfd,0x7c,0xcd,0x13,0xd6
test_output:
    .byte 0x47,0x8a,0x7c,0x90,0xb7,0xe4,0x33,0x39,0x5a,0x06,0x77,0xa5,0xa7,0x4a,0x08,0xf0
    .byte 0x22,0xa2,0x4e,0xd2,0xc0,0xdf,0xdb,0x52,0x6a,0xac,0x82,0xa4,0x88,0xae,0xc2,0x75
sys_read: .asciz "risc0_zkvm_platform::syscall::nr::SYS_READ"
sys_write: .asciz "risc0_zkvm_platform::syscall::nr::SYS_WRITE"
