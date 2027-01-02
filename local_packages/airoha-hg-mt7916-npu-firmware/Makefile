include $(TOPDIR)/rules.mk

PKG_NAME:=airoha-hg-mt7916-npu-firmware
PKG_SOURCE_DATE:=2026-11-16
PKG_SOURCE_VERSION:=7d2e33b7795106561066906ac3e299ab6791ff1b
PKG_RELEASE:=2
PKG_LICENSE:=GPL-2.0-only
PKG_LICENSE_FILES:=LICENSE
PKG_VERSION:=2026.11.16~7d2e33b7
PKG_SOURCE:=$(PKG_NAME)-$(PKG_VERSION).tar.xz
PKG_SOURCE_URL:=file://$(CURDIR)/source
PKG_HASH:=6f5f59fb56b7f334dbd3224277db34607bb8bc9783f2219309e5724f16067bd0
# Unmodified pinned source archive is shipped alongside this package. Standard
# OpenWrt download/cache handling verifies PKG_HASH without contacting upstream.
# build.py independently checks all 154 source files, including LICENSE.
HG_EXPERIMENTAL:=$(TOPDIR)/package/custom/mtwifi-an7581/experimental
PKG_FILE_DEPENDS:=$(HG_EXPERIMENTAL)/opennpu $(HG_EXPERIMENTAL)/airoha-rx/hg_npu_fw_abi.h $(HG_EXPERIMENTAL)/airoha-rx/hg_npu_ppe_abi.h $(HG_EXPERIMENTAL)/airoha-rx/hg_npu_ppe_packet.h
PKG_BUILD_DEPENDS:=mtwifi-an7581

include $(INCLUDE_DIR)/package.mk

define Package/airoha-hg-mt7916-npu-firmware
  SECTION:=firmware
  CATEGORY:=Firmware
  TITLE:=Matched HG5585F MT7916 OpenNPU RX/TX and PPE firmware
  DEPENDS:=@TARGET_airoha_an7581 +kmod-mtwifi-an7581
endef

define Package/airoha-hg-mt7916-npu-firmware/description
  Source-built, pinned RV32 firmware for the private HG MT7916 transport ABI.
  Requires the matching driver and board firmware-name properties. Installs
  separate files without overwriting generic wired-NPU firmware. Experimental:
  includes primary-AP PPE wireless flows; hardware validation is pending.
endef

define Build/Compile
	python3 $(HG_EXPERIMENTAL)/opennpu/build.py \
		--source-directory $(PKG_BUILD_DIR) \
		--output $(PKG_BUILD_DIR)/hg-output \
		--artifact-dir $(PKG_BUILD_DIR)/hg-artifacts \
		--jobs 4
endef

define Package/airoha-hg-mt7916-npu-firmware/install
	$(INSTALL_DIR) $(1)/lib/firmware/airoha $(1)/usr/share/hg-npu
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/hg-artifacts/an7581_mt7916_npu_rv32.bin $(1)/lib/firmware/airoha/hg_mt7916_npu_rv32.bin
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/hg-artifacts/an7581_mt7916_npu_data.bin $(1)/lib/firmware/airoha/hg_mt7916_npu_data.bin
	$(INSTALL_DATA) $(PKG_BUILD_DIR)/hg-artifacts/RESULT.json $(1)/usr/share/hg-npu/firmware-build.json
endef

$(eval $(call BuildPackage,airoha-hg-mt7916-npu-firmware))
