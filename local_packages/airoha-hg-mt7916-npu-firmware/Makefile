include $(TOPDIR)/rules.mk

PKG_NAME:=airoha-hg-mt7916-npu-firmware
PKG_SOURCE_DATE:=2026-11-16
PKG_SOURCE_VERSION:=7d2e33b7795106561066906ac3e299ab6791ff1b
PKG_RELEASE:=1
PKG_LICENSE:=GPL-2.0-only
PKG_LICENSE_FILES:=LICENSE
PKG_SOURCE_PROTO:=git
PKG_SOURCE_URL:=https://sirherobrine23.com.br/airoha/OpenNPU.git
# The complete pinned export is independently SHA256-checked by build.py,
# including LICENSE. Dirty files and generated objects are never consumed.
PKG_MIRROR_HASH:=skip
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
