/*
 * LD_PRELOAD shim: hide V4L2's multi-planar ("M") pixel formats from format enumeration, so
 * GStreamer's v4l2src picks the single-buffer equivalent.
 *
 * The Rockchip ISP offers both NV12 and NV12M (NM12). v4l2src always prefers the multi-planar
 * one when it exists, and then the ISP writes Y and UV into separate buffers, which the MPP
 * encoder can't import as one frame: every frame gets copied on the CPU. With NV12M hidden,
 * v4l2src uses NV12 and hands the ISP's buffers to the encoder as they are.
 *
 * Build: cc -O2 -shared -fPIC -o v4l2-contig.so v4l2-contig.c -ldl
 * Use:   LD_PRELOAD=/usr/local/lib/v4l2-contig.so gst-launch-1.0 v4l2src ...
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdarg.h>
#include <linux/videodev2.h>

static int hidden(__u32 fourcc)
{
	switch (fourcc) {
	case V4L2_PIX_FMT_NV12M:
	case V4L2_PIX_FMT_NV21M:
	case V4L2_PIX_FMT_NV16M:
	case V4L2_PIX_FMT_NV61M:
	case V4L2_PIX_FMT_YUV420M:
	case V4L2_PIX_FMT_YVU420M:
	case V4L2_PIX_FMT_YUV422M:
	case V4L2_PIX_FMT_YUV444M:
		return 1;
	}
	return 0;
}

int ioctl(int fd, unsigned long request, ...)
{
	static int (*real_ioctl)(int, unsigned long, ...);
	struct v4l2_fmtdesc *desc;
	__u32 want, i, shown = 0;
	va_list ap;
	void *arg;
	int ret;

	va_start(ap, request);
	arg = va_arg(ap, void *);
	va_end(ap);

	if (!real_ioctl)
		real_ioctl = (int (*)(int, unsigned long, ...))dlsym(RTLD_NEXT, "ioctl");

	if (request != VIDIOC_ENUM_FMT)
		return real_ioctl(fd, request, arg);

	/* Renumber: index N is the Nth format that isn't hidden. */
	desc = arg;
	want = desc->index;
	for (i = 0;; i++) {
		desc->index = i;
		ret = real_ioctl(fd, request, desc);
		if (ret < 0 || (!hidden(desc->pixelformat) && shown++ == want)) {
			desc->index = want;
			return ret;
		}
	}
}
