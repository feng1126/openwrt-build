# HG5585F variants share parallel NAND, PON, MT7916D, and dual USB.
define Device/fiberhome_hg5585f-common
  $(call Device/FitImageLzma)
  DEVICE_VENDOR := FiberHome
  DEVICE_DTS_CONFIG := config@1
  KERNEL_LOADADDR := 0x8a000000
  BLOCKSIZE := 128k
  PAGESIZE := 2048
  UBOOTENV_IN_UBI := 1
  KERNEL_IN_UBI := 1
  KERNEL := kernel-bin | lzma
  KERNEL_INITRAMFS_SUFFIX := -recovery.itb
  IMAGES := sysupgrade.itb
  # PON and MT7916D read per-device calibration from factory UBI NVMEM cells.
  DEVICE_PACKAGES := kmod-gpio-button-hotplug kmod-leds-gpio kmod-usb3 \
    kmod-airoha-paged-bosa kmod-airoha-xpon airoha-ponctl airoha-pond \
	 kmod-mt7915e kmod-mt7916-firmware wpad-openssl \
	 fitblk nand-utils ubi-utils kmod-usb-storage
endef

# Expand FIT rules after DEVICE_DTS so each variant embeds its own DTB.
define Device/fiberhome_hg5585f-images
  KERNEL_INITRAMFS := kernel-bin | lzma | \
	fit lzma $$(KDIR)/image-$$(DEVICE_DTS).dtb with-initrd | pad-to 128k
  IMAGE/sysupgrade.itb := append-kernel | \
	fit lzma $$(KDIR)/image-$$(DEVICE_DTS).dtb external-static-with-rootfs | \
	append-metadata
endef

define Device/fiberhome_hg5585f-cu
  $(call Device/fiberhome_hg5585f-common)
  DEVICE_MODEL := HG5585F
  DEVICE_VARIANT := CU
  DEVICE_DTS := an7581-fiberhome-hg5585f-cu
  SUPPORTED_DEVICES += fiberhome,hg5585f-cu-usb-sfp
  $(call Device/fiberhome_hg5585f-images)
endef
TARGET_DEVICES += fiberhome_hg5585f-cu
