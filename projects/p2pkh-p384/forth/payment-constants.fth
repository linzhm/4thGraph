( Public P-384 domain parameters, generator multiples and shared PUSHTX fragments. )

: p384-field ( script -- script )
    bytes-hex fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeffffffff0000000000000000ffffffff bsv-num-be
;

: p384-order ( script -- script )
    bytes-hex ffffffffffffffffffffffffffffffffffffffffffffffffc7634d81f4372ddf581a0db248b0a77aecec196accc52973 bsv-num-be
;

: p384-b ( script -- script )
    bytes-hex b3312fa7e23ee7e4988e056be3f82d19181d9c6efe8141120314088f5013875ac656398d8a2ed19d2a85c8edd3ec2aef bsv-num-be
;

: p384-three-b ( script -- script )
    bytes-hex 19938ef7a6bcb7adc9aa1043abe8874b4858d54cfb83c336093c19adf03a96125302acaa9e8c74d77f915ac77bc480cf bsv-num-be
;

: p384-generator-table ( -- script )
    bsv-empty
    op-0 op-1 op-0
    bytes-hex b70a7672385e543a6c2955bf5df20255382a5482e041f759989ba78b623b1d6e74ad20f31ec7b18e37058bbe22ca87aa00 bsv-push
    bytes-hex 5f0eea907c1d437a9d817e1dceb1600ac0b8f0b51331dae97c149a28bd1df4f829dc9292bf989e5d6f2c26964ade1736 bsv-push
    op-1
    bytes-hex 61df9552c7a9965bf8640ebe6ee8e04f9e6eb99fd107d251d634f4a659590289f0975bc545002669d9d2a37b0599d908 bsv-push
    bytes-hex 800e940a701e50612de2394de943fd5f25b46a255f504e903ec46cbc75d875b274ba6dfddfe8bfb7ed3c1b5bfaf1808e00 bsv-push
    op-1
    bytes-hex 31c80005c7e5d7020d582650aebb08b4a66d56d340f2a4be06cd2d2010399dcb987ddc5f7e3c796414fa6f60d4417a07 bsv-push
    bytes-hex f11d2f0a60285fb698d2b5e46bbd4ac2ac1e11dc0e4c68f7a55a11851cb4208599fca90296be0b7d83420c0bcaf795c900 bsv-push
    op-1
    bytes-hex 35183ec631d6efe120513a7e59a189159dfcdc51adc85da5aca04c0bbd09e797eb1d3277d9aac8c19892ac52cd518213 bsv-push
    bytes-hex 67ed70b2021c9f5469a5bb37be8773eddca42a79cf630eabf309bc8a915dc46d6156ab8181a2e831162ea66998e2caca00 bsv-push
    op-1
    bytes-hex bc846d83c3dbbc0ae697a21c4a2f8837b08365e5cb61664fc58ff9bf1de508f267e425a05eac3c5777c751c2a224de11 bsv-push
    bytes-hex 3a71c1e6ab14441833fbe80a6d687731eb1a90b63365988ce8ded55477444b28c5e7000ae937580f2df94074c796a68f00 bsv-push
    op-1
    bytes-hex dfc5354e85f03709e530ff02727d312130385762f241bd1ca55d0f7fbbbc3ec3d3152d6fd2e06f22b2d264d0ace17b62 bsv-push
    bytes-hex 34f9f0d308a433173165e1848d5bc40416441537614f86994c774f645253c9b275154fc1a6dde61bc2b1f8b34c6a7609 bsv-push
    op-1
    bytes-hex e1d0b68fb4050f04b2ebb9556f52058b501c7bfa9dcc582dfa5feafb97e96fadfedf4e23bf8e9ff28847ce65731d3c28 bsv-push
    bytes-hex 8cef12c5da4c66649e8fa732de4ed8305622bd1dd02cc9d9299779ed67d8611a4790168cdbef52ba881be46190c9759400 bsv-push
    op-1
    bytes-hex 7dc822d869b2e9e6ecd503f4d658325afb116f25733c0c900a1958be7f22bf453438faa697421175bee096a58e779216 bsv-push
    bytes-hex d20a2b02a4bf6a6f8d70d1cde9e1ad6b19ec0eecc2301cbdd41c526ddc4a55220efdb83dba8853836a10d4005736d2dc00 bsv-push
    op-1
    bytes-hex 8b11791046e4555c53b9e2fe8b5288c3216efb85e21ecbc6bad36f1e29f716228fb725b0b829bff13ecb9b04a4390a8f00 bsv-push
    bytes-hex f84a66acf9a42d26681bd5dffe3e749e02b3d9ae548867b7c600c4a37c3d9b9a79a9c322534a2c45d601b638147ec762 bsv-push
    op-1
    bytes-hex fb586618132dcba91af97b50ab858eedcc381229295c1d93889e9bb7902d374f86de4fefd6298d67ec7ed63b56c569a600 bsv-push
    bytes-hex dd213ab76a4f7897d988822495816d29a805b7c378df02c5313c180c551901f7ddecf0b53d08d9229f27c1e72ab788a900 bsv-push
    op-1
    bytes-hex d8ddb4553b6f3526d681fb3a6eb649478c3f2d8914fdc95674c33758ed35e97fc5164890c2ee1eda98b9a77de2569009 bsv-push
    bytes-hex bbe0c53881ba5d7d35ffaa6312d5665425a3521bf493ff43fd63c3dfd8eec46f39e0c54a5405856896ab304e230c4c2e bsv-push
    op-1
    bytes-hex 22702a7da72eda66b47c81da225e4ada0614481a69f28a64210e6d1fe4d52e8cd083f6dc21c43aab8992d49b347a2a9500 bsv-push
    bytes-hex 6ed11be2ccbaf69e223e748945a61a030db59661098b02b9eba018ce3680fb092e6ff6e6ea2d056305bcb584af0f32a000 bsv-push
    op-1
    bytes-hex e7bc5c3b1ecaf1aa1b9fd9ab41f4e59e131cf1f0d1bc67623f871ff0f9bf3296abc6fc2f00f5daaf5bea7ab697ba67a500 bsv-push
    bytes-hex cc29f43627a123647d8a217282cb6b77667d8557e09b3286c02e934650598551cc4e16af47414e6418339f98b3381bde00 bsv-push
    op-1
    bytes-hex a09ef5f0cc9a203766de02bc4da2ab412cca1c65eb41e55dc97d3ed2ff1d7b87b0d2891b48acbe6b39c2fb444df9c8e800 bsv-push
    bytes-hex 88b8671b9e5ceed722de0955a08b46fc480f9da0139431c8798d72e79161b833a9c852def6cb2b93e08afc5643e41a8900 bsv-push
    op-1
    bytes-hex 0b8606961a70884b3b38b6107a5549a89c4e7cdaf7f9215b201cf0ff5641a922555213d8115cc18c05012bb3c83fd1b300 bsv-push
    bytes-hex 62bdf7338d585d9850af84b2f8248d83d9bfdf734311d184f49a741da1c4baee1b4b1636259b041ba66291dfe7192915 bsv-push
    op-1
;

: p384-authorize ( script -- script )
    op-depth op-3 op-numequalverify op-dup op-0 op-equal op-over op-1 op-equal op-boolor op-verify
    op-dup op-toaltstack op-2 op-pick op-size op-4 op-sub op-split op-nip op-1 op-split
    bytes-hex 000000 bsv-push op-equalverify op-dup bytes-hex 5f bsv-push op-and op-bin2num
    bytes-hex 41 bsv-push bytes-hex 44 bsv-push op-within op-verify op-toaltstack op-if
    op-fromaltstack op-dup op-toaltstack bytes-hex 7f bsv-push op-and bytes-hex 43 bsv-push
    op-equalverify op-over op-size bytes-hex a700 bsv-push op-numequalverify bytes-hex 68 bsv-push
    op-split op-nip op-11 op-split op-drop bytes-hex 0a636161ad67ab616168ac bsv-push op-equalverify
    op-over bytes-hex 7f bsv-push op-split op-nip bytes-hex 20 bsv-push op-split op-drop op-0
    bytes-hex 20 bsv-push op-num2bin op-equalverify op-else op-fromaltstack op-dup op-toaltstack
    bytes-hex 20 bsv-push op-and bytes-hex 20 bsv-push op-equal op-notif op-over op-size
    bytes-hex a100 bsv-push op-numequalverify bytes-hex 68 bsv-push op-split op-nip op-5 op-split
    op-drop bytes-hex 04616168ac bsv-push op-equalverify op-endif op-endif
;

: p384-bind ( script -- script )
    op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1
    op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split
    op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1
    op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split
    op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-swap op-cat op-swap
    op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap
    op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap
    op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap
    op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap
    op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    bytes-hex 00 bsv-push op-cat op-bin2num
    bytes-hex 9817f8165b81f259d928ce2ddbfc9b02070b87ce9562a055acbbdcf97e66be79 bsv-push op-add
    bytes-hex 414136d08c5ed2bf3ba048afe6dcaebafeffffffffffffffffffffffffffffff00 bsv-push op-tuck
    op-mod op-dup op-verify op-tuck op-sub op-min op-size op-toaltstack bytes-hex 20 bsv-push
    op-num2bin op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split
    op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1
    op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split
    op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1
    op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-1 op-split op-swap op-cat
    op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat op-swap op-cat
    bytes-hex 20 bsv-push op-fromaltstack op-sub op-split op-nip op-size op-tuck op-toaltstack
    op-cat
    bytes-hex 022079be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f8179802 bsv-push
    op-swap op-cat op-fromaltstack bytes-hex 24 bsv-push op-add bytes-hex 30 bsv-push op-swap
    op-cat op-swap op-cat op-fromaltstack op-cat op-dup op-4 op-split op-nip bytes-hex 20 bsv-push
    op-split op-drop op-2 op-swap op-cat op-fromaltstack op-dup op-if op-toaltstack op-over op-size
    op-1sub op-split op-nip bytes-hex 20 bsv-push op-or op-over op-1 op-split op-nip op-dup op-1
    op-split op-nip bytes-hex 02207a bsv-push op-swap op-cat op-cat bytes-hex 30440220 bsv-push
    op-swap op-cat op-swap op-cat op-over op-fromaltstack op-endif op-codeseparator op-if op-nop
    op-nop op-checksigverify op-else op-codeseparator op-nop op-nop op-endif op-checksig
;
