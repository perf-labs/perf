#include <dirent.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>

__attribute__((noinline))
int ext_chain(int x) {
    char buf[4] = {'a', 'b', 'c', 0};
    const char *p = strchr(buf, 'b');
    if (!p)
        return 0;
    if (strlen(p) == 2)
        return x > 0 ? 1 : 3;
    return 4;
}

__attribute__((noinline))
int ext_env(int x) {
    const char *value = getenv("PERF_EXTERNAL_CALL_TEST");
    return value ? (int)strlen(value) + x : x + 1;
}

__attribute__((noinline))
int ext_errno(int x) {
    errno = x;
    return errno;
}

__attribute__((noinline))
int ext_dir(void) {
    DIR *dir = opendir(".");
    if (!dir)
        return 0;
    struct dirent *entry = readdir(dir);
    closedir(dir);
    return entry ? 1 : 2;
}

int main(void) {
    return ext_chain(1) + ext_env(1) + ext_errno(1) + ext_dir();
}
