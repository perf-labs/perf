// Open-addressing hash map lookup.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 %s -o %t.o
// RUN: perf benchmark %t.o:flat_map_find --data.arg0=42 -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for table probes, --branch=predictable for probe branches, or -m throughput; add -e cycles

const CAPACITY: usize = 1024;

#[derive(Clone, Copy)]
struct Entry {
    key: u64,
    value: i64,
    state: u8,
}

impl Entry {
    const EMPTY: Self = Self {
        key: 0,
        value: 0,
        state: 0,
    };
}

const fn hash(key: u64) -> u64 {
    let mut key = key;
    key ^= key >> 33;
    key = key.wrapping_mul(0xff51afd7ed558ccd);
    key ^= key >> 33;
    key = key.wrapping_mul(0xc4ceb9fe1a85ec53);
    key ^= key >> 33;
    key
}

const fn build_table() -> [Entry; CAPACITY] {
    let mut table = [Entry::EMPTY; CAPACITY];
    let mut key = 1u64;
    while key <= 512 {
        let mut slot = (hash(key) as usize) & (CAPACITY - 1);
        while table[slot].state != 0 {
            slot = (slot + 1) & (CAPACITY - 1);
        }
        table[slot] = Entry {
            key,
            value: (key * 7) as i64,
            state: 1,
        };
        key += 1;
    }
    table
}

static LOOKUP_TABLE: [Entry; CAPACITY] = build_table();

#[no_mangle]
pub extern "C" fn flat_map_find(key: u64) -> i64 {
    let mut slot = (hash(key) as usize) & (CAPACITY - 1);
    while LOOKUP_TABLE[slot].state != 0 {
        if LOOKUP_TABLE[slot].state == 1 && LOOKUP_TABLE[slot].key == key {
            return LOOKUP_TABLE[slot].value;
        }
        slot = (slot + 1) & (CAPACITY - 1);
    }
    -1
}
