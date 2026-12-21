// Structured records: DWARF fields, source mapping, and control-flow graphs.
// REQUIRES: x86_64, g++
// RUN: g++ -O3 -g -std=c++20 -c %s -o %t.o
// RUN: perf analyze %t.o:'record_score(Record*)' -e index,assembly-intel,source-debug,field-name,field-offset,field-size --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:'record_score(Record*)' -e index,depth,assembly-intel,latency,throughput --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2'
// RUN: perf analyze %t.o:'record_score(Record*)' -e address,size,assembly-intel --data.arg0=0x4200000000 '--data[0x4200000000]=7' '--data[0x4200000008]=3' '--data[0x4200000010]=5' '--data[0x4200000018]=2' | perf plot --backend=ascii --figure.figsize='[10,6]' -t cfg
// TIP: pin --mode=disassemble or trace; add --filter '`field-name` == "record->item.count"' or --arch=SKX

struct Item {
    long value{};
    long count{};
    long weight{};
};

struct Record {
    Item item{};
    long scale{};
};

[[nodiscard]] auto record_score(Record* record) -> long {
    if (record->item.count <= 0) [[unlikely]] {
        return record->item.weight;
    }
    return record->item.value * record->item.count +
           record->item.weight * record->scale;
}
