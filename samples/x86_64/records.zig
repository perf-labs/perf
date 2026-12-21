// Structured records: DWARF fields, source mapping, and control-flow graphs.
// REQUIRES: x86_64, zig
// RUN: zig build-obj -O ReleaseFast %s -femit-bin=%t.o
// RUN: perf analyze %t.o:record_score -e index,assembly-intel,source-debug,field-name,field-offset,field-size --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:record_score -e index,depth,assembly-intel,latency,throughput --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:record_score -e address,size,assembly-intel --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2' | perf plot --backend=ascii --figure.figsize='[10,6]' -t cfg
// TIP: pin --mode=disassemble or trace; add --filter '`field-name` == "record->item.count"' or --arch=SKX

const Item = extern struct {
    value: i64,
    count: i64,
    weight: i64,
};

const Record = extern struct {
    item: Item,
    scale: i64,
};

export fn record_score(record: *const Record) i64 {
    if (record.item.count <= 0) {
        return record.item.weight;
    }
    return record.item.value * record.item.count +
        record.item.weight * record.scale;
}
