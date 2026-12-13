/* Process-local V4L2 capture adapter for the K2 Plus cam_app.
 * Only the private, inherited tmpfs file accepts these capture requests.
 * cam_app maps the three slots using its normal mmap path. A dequeue requests
 * the next frame over a private socket. Requeue releases the slot.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/videodev2.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define SLOT (1024u * 1024)
#define COUNT 3
_Static_assert(VIDIOC_S_FMT == 0xc0cc5605 && VIDIOC_DQBUF == 0xc0445611 &&
               VIDIOC_REQBUFS == 0xc0145608 && VIDIOC_S_PARM == 0xc0cc5616,
               "Expected K2 32-bit ARM capture ABI");

/* The K2 ARM glibc 2.29 runtime uses the Linux v3 stat layout. The cross
 * compiler's fstat wrapper selects version 0, rejected with EINVAL by this
 * firmware. Match the ABI used by the stock cam_app for both descriptors. */
_Static_assert(sizeof(struct stat) == 88 && offsetof(struct stat, st_ino) == 12 &&
               offsetof(struct stat, st_mode) == 16 && offsetof(struct stat, st_size) == 44,
               "Expected K2 ARM Linux v3 stat layout");
extern int __fxstat(int version, int fd, struct stat *info);

static int camera_stat(int fd, struct stat *info) {
    return __fxstat(3, fd, info);
}

static int channel = -1, camera = -1;
static struct stat backing;
static unsigned queued, cursor, running, sequence;

__attribute__((constructor)) static void setup(void) {
    const char *file = getenv("K2_FRAME_FD"), *sock = getenv("K2_REQUEST_FD");
    if (!file || !sock) return;
    int fd = atoi(file), s = atoi(sock);
    unsetenv("LD_PRELOAD");
    unsetenv("K2_FRAME_FD");
    unsetenv("K2_REQUEST_FD");
    if (fd < 3 || s < 3 || camera_stat(fd, &backing) || !S_ISREG(backing.st_mode) ||
        backing.st_size != COUNT * SLOT || fcntl(fd, F_SETFD, FD_CLOEXEC) ||
        fcntl(s, F_SETFD, FD_CLOEXEC)) _exit(112);
    channel = s;
}

static int capture(unsigned long op, void *arg) {
    struct v4l2_format *fmt = arg;
    struct v4l2_streamparm *rate = arg;
    struct v4l2_requestbuffers *req = arg;
    struct v4l2_buffer *b = arg;
    uint32_t index, length;
    struct timespec now;
    switch (op) {
    case VIDIOC_S_FMT:
        if (fmt->type != V4L2_BUF_TYPE_VIDEO_CAPTURE || fmt->fmt.pix.width != 1920 ||
            fmt->fmt.pix.height != 1080 || fmt->fmt.pix.pixelformat != V4L2_PIX_FMT_H264)
            break;
        fmt->fmt.pix.field = V4L2_FIELD_NONE;
        fmt->fmt.pix.sizeimage = SLOT;
        return 0;
    case VIDIOC_S_PARM:
    case VIDIOC_G_PARM:
        if (rate->type != V4L2_BUF_TYPE_VIDEO_CAPTURE) break;
        rate->parm.capture.capability = V4L2_CAP_TIMEPERFRAME;
        rate->parm.capture.timeperframe = (struct v4l2_fract){1, 15};
        return 0;
    case VIDIOC_REQBUFS:
        if (req->type != V4L2_BUF_TYPE_VIDEO_CAPTURE || req->memory != V4L2_MEMORY_MMAP ||
            req->count != COUNT || running) break;
        queued = cursor = sequence = 0;
        return 0;
    case VIDIOC_QUERYBUF:
    case VIDIOC_QBUF:
        if (b->index >= COUNT || b->type != V4L2_BUF_TYPE_VIDEO_CAPTURE ||
            b->memory != V4L2_MEMORY_MMAP) break;
        if (op == VIDIOC_QBUF) queued |= 1u << b->index;
        b->length = SLOT;
        b->m.offset = SLOT * b->index;
        return 0;
    case VIDIOC_STREAMON:
        if (queued != (1u << COUNT) - 1) break;
        running = 1;
        return 0;
    case VIDIOC_DQBUF:
        if (!running || !queued) break;
        while (!(queued & (1u << cursor))) cursor = (cursor + 1) % COUNT;
        index = cursor;
        if (send(channel, &index, sizeof(index), MSG_NOSIGNAL) != sizeof(index) ||
            recv(channel, &length, sizeof(length), MSG_WAITALL) != sizeof(length) ||
            !length || length > SLOT || clock_gettime(CLOCK_MONOTONIC, &now))
            _exit(113);
        queued &= ~(1u << index);
        cursor = (cursor + 1) % COUNT;
        memset(b, 0, sizeof(*b));
        b->type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
        b->memory = V4L2_MEMORY_MMAP;
        b->index = index;
        b->m.offset = SLOT * index;
        b->length = SLOT;
        b->bytesused = length;
        b->sequence = sequence++;
        b->field = V4L2_FIELD_NONE;
        b->flags = V4L2_BUF_FLAG_MAPPED | V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC;
        b->timestamp.tv_sec = now.tv_sec;
        b->timestamp.tv_usec = now.tv_nsec / 1000;
        return 0;
    case VIDIOC_STREAMOFF:
        running = queued = 0;
        return 0;
    }
    errno = EINVAL;
    return -1;
}

int ioctl(int fd, unsigned long request, ...) {
    va_list args;
    va_start(args, request);
    void *arg = va_arg(args, void *);
    va_end(args);
    if (channel >= 0 && camera < 0 && request == VIDIOC_S_FMT) {
        struct stat target;
        if (!camera_stat(fd, &target) && target.st_dev == backing.st_dev &&
            target.st_ino == backing.st_ino) camera = fd;
    }
    if (fd >= 0 && fd == camera) return capture(request, arg);
    return syscall(SYS_ioctl, fd, request, arg);
}
