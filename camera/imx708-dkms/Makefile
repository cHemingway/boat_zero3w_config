# Out-of-tree build of imx708_boat.ko; dkms.conf passes the kernel tree.
obj-m := imx708_boat.o
imx708_boat-y := imx708.o

KDIR ?= /lib/modules/$(shell uname -r)/build

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) modules

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean
