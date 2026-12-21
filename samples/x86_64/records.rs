// Structured records: DWARF fields, source mapping, and control-flow graphs.
// REQUIRES: x86_64, rustc
// RUN: rustc --edition 2021 --emit=obj --crate-type lib -C panic=abort -C opt-level=3 -C debuginfo=2 %s -o %t.o
// RUN: perf analyze %t.o:record_score -e index,assembly-intel,source-decompile-rust,field-name,field-offset,field-size --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:record_score -e index,depth,assembly-intel,latency,throughput --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:record_score -e address,size,assembly-intel --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2' | perf plot --backend=ascii --figure.figsize='[10,6]' -t cfg
// TIP: pin --mode=disassemble or trace; add --filter '`field-name` == "record->item.count"' or --arch=SKX

#[repr(C)]
pub struct Item {
    pub value: i64,
    pub count: i64,
    pub weight: i64,
}

#[repr(C)]
pub struct Record {
    pub item: Item,
    pub scale: i64,
}

#[no_mangle]
pub unsafe extern "C" fn record_score(record: *const Record) -> i64 {
    if (*record).item.count <= 0 {
        return (*record).item.weight;
    }
    (*record).item.value * (*record).item.count + (*record).item.weight * (*record).scale
}
