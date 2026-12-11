/* Container compatibility setup before Android's dynamically linked init.
 * Run only with private PID/cgroup/mount namespaces and the host guard. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/wait.h>
#include <unistd.h>

static void fail(const char *message) { perror(message); exit(1); }
static void mkdir_ok(const char *path) {
    if (mkdir(path, 0755) && errno != EEXIST) fail(path);
}
static void probe(const char *path) {
    pid_t child = fork();
    if (child < 0) fail("fork");
    if (!child) { execl(path, path, NULL); _exit(127); }
    int status;
    if (waitpid(child, &status, 0) != child || !WIFEXITED(status) || WEXITSTATUS(status)) {
        fprintf(stderr, "Host guard probe failed: %s\n", path); exit(1);
    }
}
static void shadow_control(const char *name, const char *target, int required) {
    char source[128];
    snprintf(source, sizeof(source), "/guard-state/%s", name);
    FILE *file = fopen(target, "r");
    int current = -1;
    if (!file) fail(target);
    if (fscanf(file, "%d", &current) != 1) fail("read mmap entropy");
    fclose(file);
    if ((required >= 0 && current != required) || (required < 0 && current != 1 && current != 2)) {
        fprintf(stderr, "Host %s=%d, Android requires %d; refusing to change host settings\n",
                name, current, required); exit(1);
    }
    file = fopen(source, "w");
    if (!file) fail(source);
    fprintf(file, "%d\n", current);
    if (fclose(file)) fail("write private mmap entropy");
    if (mount(source, target, NULL, MS_BIND, NULL)) fail("shadow mmap entropy");
    struct statfs info;
    if (statfs(target, &info) || info.f_type != 0x01021994) fail("mmap shadow is not tmpfs");
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--check")) {
        const char *paths[] = {"/proc/sys/vm/mmap_rnd_bits", "/proc/sys/vm/mmap_rnd_compat_bits",
                              "/proc/sys/kernel/unprivileged_bpf_disabled"};
        for (size_t i = 0; i < sizeof(paths)/sizeof(paths[0]); ++i) {
            struct statfs info;
            if (statfs(paths[i], &info) || info.f_type != 0x01021994) {
                fprintf(stderr, "Not a private tmpfs control: %s\n", paths[i]); return 1;
            }
        }
        puts("private_sysctl_files=1"); return 0;
    }
    if (getpid() != 1) { fprintf(stderr, "Must run as container PID 1\n"); return 1; }
    probe("/guard-probe");
    probe("/guard-probe32");
    mkdir_ok("/guard-state");
    if (mount("tmpfs", "/guard-state", "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC,
              "mode=0700,size=1m")) fail("private guard state");
    shadow_control("mmap_rnd_bits", "/proc/sys/vm/mmap_rnd_bits", 32);
    shadow_control("mmap_rnd_compat_bits", "/proc/sys/vm/mmap_rnd_compat_bits", 16);
    shadow_control("unprivileged_bpf_disabled", "/proc/sys/kernel/unprivileged_bpf_disabled", -1);
    // New libprocessgroup expects these roots before starting critical services.
    // Docker exposes only this container's cgroup subtree in its private namespace.
    const char *roots[] = {"/sys/fs/cgroup/system", "/sys/fs/cgroup/apps"};
    for (size_t i = 0; i < sizeof(roots)/sizeof(roots[0]); ++i) {
        mkdir_ok(roots[i]);
        if (chown(roots[i], 1000, 1000) || chmod(roots[i], 0775)) fail(roots[i]);
    }
    char **args = calloc((size_t)argc + 2, sizeof(char *));
    if (!args) fail("calloc");
    args[0] = "/init";
    args[1] = "androidboot.hardware=redroid";
    for (int i = 1; i < argc; ++i) args[i + 1] = argv[i];
    execv(args[0], args);
    fail("exec Android init");
}
