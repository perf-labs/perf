struct Pair {
  double first;
  double second;
};

struct Record {
  long id;
  double value;
  int count;
  struct Pair pair;
};

struct Record record = {1, 2.5, 3, {4.0, 5.0}};

__attribute__((noinline)) double record_value(struct Record *r) {
  return r->value + r->pair.second;
}

__attribute__((noinline)) double global_value(void) {
  return record.value + record.pair.second;
}

int main(void) { return (int)(record_value(&record) + global_value()); }
