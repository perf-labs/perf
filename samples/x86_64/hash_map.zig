// Open-addressing hash map lookup.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast -fPIC %s -femit-bin=%t.o
// RUN: perf benchmark %t.o:flat_map_find --data.arg0=42 -m throughput --dcache=hot,warm,cool,cold --branch=predictable,unpredictable --dtlb=hot --icache=hot --itlb=hot --code.align=16 --func.align=16 --func.order=native
// TIP: pin --dcache=hot for table probes, --branch=predictable for probe branches, or -m throughput; add -e cycles

const capacity = 1024;

const Entry = struct {
    key: u64 = 0,
    value: i64 = 0,
    state: u8 = 0,
};

fn hash(key: u64) u64 {
    var k = key;
    k ^= k >> 33;
    k *%= 0xff51afd7ed558ccd;
    k ^= k >> 33;
    k *%= 0xc4ceb9fe1a85ec53;
    k ^= k >> 33;
    return k;
}

const lookup_table: [capacity]Entry = blk: {
    @setEvalBranchQuota(10000);
    var table = [_]Entry{.{}} ** capacity;
    var key: u64 = 1;
    while (key <= 512) : (key += 1) {
        var slot: usize = @intCast(hash(key) & (capacity - 1));
        while (table[slot].state != 0) {
            slot = (slot + 1) & (capacity - 1);
        }
        table[slot] = Entry{
            .key = key,
            .value = @intCast(key * 7),
            .state = 1,
        };
    }
    break :blk table;
};

export fn flat_map_find(key: u64) i64 {
    var slot: usize = @intCast(hash(key) & (capacity - 1));
    while (lookup_table[slot].state != 0) {
        if (lookup_table[slot].state == 1 and lookup_table[slot].key == key) {
            return lookup_table[slot].value;
        }
        slot = (slot + 1) & (capacity - 1);
    }
    return -1;
}
