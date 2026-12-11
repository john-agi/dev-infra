/* Safe live checks: never write to SysRq and never issue a filesystem shutdown
 * ioctl on a disk-backed file. A memfd cannot shut down the host root. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <signal.h>
#include <unistd.h>

int main(void) {
    int failed = 0;
    int fd = open("/proc/sysrq-trigger", O_WRONLY | O_CLOEXEC);
    int denied = fd < 0 && (errno == EACCES || errno == EPERM);
    if (fd >= 0) close(fd);
    printf("sysrq_write_open_denied=%d\n", denied);
    failed |= !denied;
    fd = memfd_create("redroid-guard-probe", MFD_CLOEXEC);
    if (fd < 0) { perror("memfd_create"); return 1; }
    unsigned int flags = 0;
    errno = 0;
    int rc = ioctl(fd, 0x8004587dUL, &flags);
    denied = rc == -1 && errno == EPERM;
    printf("filesystem_shutdown_ioctl_denied=%d\n", denied);
    failed |= !denied;
    /* ioctl's request is truncated to 32 bits by the kernel. */
    errno = 0;
    rc = ioctl(fd, 0x18004587dUL, &flags);
    denied = rc == -1 && errno == EPERM;
    printf("filesystem_shutdown_ioctl_alias_denied=%d\n", denied);
    failed |= !denied;
    close(fd);
    int pipefd[2], available = -1;
    if (pipe(pipefd)) { perror("pipe"); return 1; }
    rc = ioctl(pipefd[0], FIONREAD, &available);
    printf("ordinary_ioctl_allowed=%d\n", rc == 0 && available == 0);
    failed |= rc != 0 || available != 0;
    close(pipefd[0]); close(pipefd[1]);
    /* Invalid magic values cannot reboot even without a filter. Run in a
     * child because the reviewed filter must terminate only that process. */
    pid_t child = fork();
    if (child < 0) { perror("fork"); return 1; }
    if (!child) { syscall(SYS_reboot, 0, 0, 0, 0); _exit(1); }
    int status;
    if (waitpid(child, &status, 0) != child) { perror("waitpid"); return 1; }
    int killed = WIFSIGNALED(status) && WTERMSIG(status) == SIGSYS;
    printf("reboot_syscall_terminated=%d\n", killed);
    failed |= !killed;
    return failed;
}
