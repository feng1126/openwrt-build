include $(TOPDIR)/rules.mk
include $(INCLUDE_DIR)/kernel.mk

PKG_NAME:=mtwifi-an7581
PKG_VERSION:=7.6.7.3
PKG_RELEASE:=14
PKG_SOURCE:=mt79xx_20250408-705eb4.tar.xz
PKG_SOURCE_URL:=https://raw.githubusercontent.com/hanwckf/immortalwrt-mt798x/refs/heads/openwrt-21.02/dl
PKG_HASH:=b029d7b43c498193092dc6a3c857361c8835ce34bb306561c550ac0539784a78
PKG_BUILD_DIR:=$(KERNEL_BUILD_DIR)/$(PKG_NAME)
PKG_CONFIG_DEPENDS:=CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT
PKG_FILE_DEPENDS:=$(CURDIR)/experimental

include $(INCLUDE_DIR)/package.mk

define KernelPackage/mtwifi-an7581
  SUBMENU:=Wireless Drivers
  TITLE:=MediaTek MT7916 proprietary vendor Wi-Fi driver for AN7581
  DEPENDS:=@TARGET_airoha_an7581 +wireless-regdb
  FILES:=$(PKG_BUILD_DIR)/mt_wifi_ap/mt_wifi.ko \
	$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),$(PKG_BUILD_DIR)/hg_airoha_rx/hg_mtwifi_npu_rx.ko)
  AUTOLOAD:=$(call AutoProbe,mt_wifi)
endef

define KernelPackage/mtwifi-an7581/config
	config MTWIFI_AIROHA_NPU_RX_TRANSPORT
		bool "Build experimental Airoha NPU RX/TX host transport"
		default y if PACKAGE_airoha-hg-mt7916-npu-firmware
		default n
		help
		  Build the matched HG MT7916 RX/TX transport, firmware handshake,
		  exclusive WFDMA takeover, private token routing and stop lifecycle.
		  Requires the matching HG OpenNPU firmware selected in the board DTS.
		  Generic or legacy firmware keeps ordinary PCI mode. Includes primary
		  AP PPE flow learning and wireless egress. Hardware validation pending.
endef

define KernelPackage/mtwifi-an7581/description
  MediaTek proprietary closed-source mt_wifi driver for MT7916 on Airoha AN7581 (FiberHome HG5585F CU).
endef

# MAP/BS enables WAPP handlers. INTERWORKING and WNM_SUPPORT supply their
# GAS/WNM types and gas.o/wnm.o; MAP_R2 alone does not provide these dependencies.
# The MT798x WLAN hook/WHNAT/ra_nat ABI is unavailable on AN7581. Explicit
# command-line values prevent inherited build settings from enabling it.
# Airoha NPU RX/TX transport is controlled independently by its opt-in option.
MTWIFI_MAKE_OPTS = \
	-C "$(LINUX_DIR)" \
	$(KERNEL_MAKE_FLAGS) \
	M="$(PKG_BUILD_DIR)/mt_wifi_ap" \
	$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),KBUILD_EXTRA_SYMBOLS="$(PKG_BUILD_DIR)/hg_airoha_rx/Module.symvers") \
	$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),CONFIG_HG_AIROHA_NPU=y) \
	KCFLAGS="-Wno-error -Wno-error=implicit-function-declaration -Wno-error=int-conversion -Wno-error=incompatible-pointer-types" \
	CONFIG_SUPPORT_OPENWRT=y \
	CONFIG_WLAN_HOOK=n \
	CONFIG_WHNAT_SUPPORT=n \
	CONFIG_FAST_NAT_SUPPORT=n \
	CONFIG_CHIP_MT7916=y \
	CONFIG_FIRST_IF_MT7916=y \
	CONFIG_RT_FIRST_CARD=7916 \
	CONFIG_MT_WIFI=m \
	CONFIG_AP_SUPPORT=y \
	CONFIG_MT_AP_SUPPORT=m \
	CONFIG_WIFI_BASIC_FUNC=y \
	CONFIG_WIFI_DRIVER=y \
	CONFIG_WIFI_MT_MAC=y \
	CONFIG_MT_MAC=y \
	CONFIG_DOT11_N_SUPPORT=y \
	CONFIG_DOT11_VHT_AC=y \
	CONFIG_DOT11_HE_AX=y \
	CONFIG_SMART_CARRIER_SENSE_SUPPORT=y \
	CONFIG_DBDC_MODE=y \
	CONFIG_MULTI_PROFILE_SUPPORT=y \
	CONFIG_BS_SUPPORT=y \
	CONFIG_MAP_SUPPORT=y \
	CONFIG_MAP_R2_VER_SUPPORT=y \
	CONFIG_INTERWORKING=y \
	CONFIG_WNM_SUPPORT=y \
	CONFIG_DEFAULT_5G_PROFILE=y \
	CONFIG_CFG_SUPPORT_FALCON_MURU=y \
	CONFIG_CFG_SUPPORT_FALCON_TXCMD_DBG=y \
	CONFIG_CFG_SUPPORT_FALCON_SR=y \
	CONFIG_CFG_SUPPORT_FALCON_PP=y \
	CONFIG_WIFI_TWT_SUPPORT=y \
	CONFIG_BACKGROUND_SCAN_SUPPORT=y \
	CONFIG_THERMAL_PROTECT_SUPPORT=y \
	CONFIG_MT_DFS_SUPPORT=y \
	CONFIG_HDR_TRANS_TX_SUPPORT=y \
	CONFIG_HDR_TRANS_RX_SUPPORT=y \
	CONFIG_RATE_ADAPTION=y \
	CONFIG_MGMT_TXPWR_CTRL=y \
	CONFIG_MUMIMO_SUPPORT=y \
	CONFIG_MU_RA_SUPPORT=y \
	CONFIG_FIRST_IF_EEPROM_FLASH=y \
	CONFIG_RT_FIRST_CARD_EEPROM="flash" \
	CONFIG_WSC_INCLUDED=y \
	CONFIG_WSC_V2_SUPPORT=y \
	CONFIG_DOT11W_PMF_SUPPORT=y \
	CONFIG_TXBF_SUPPORT=y \
	CONFIG_MBSS_SUPPORT=y \
	CONFIG_APCLI_SUPPORT=y \
	CONFIG_WEXT_SPY=y \
	CONFIG_WEXT_PRIV=y \
	CONFIG_WIRELESS_EXT=y \
	CONFIG_DOT11K_RRM_SUPPORT=y \
	CONFIG_WPA3_SUPPORT=y \
	CONFIG_WSC_STA_SUPPORT=y \
	CONFIG_RTMP_FLASH_SUPPORT=y \
	CONFIG_UAPSD=y \
	CONFIG_VOW_SUPPORT=y \
	CONFIG_WDS_SUPPORT=y \
	CONFIG_ICAP_SUPPORT=y \
	CONFIG_OFFCHANNEL_SCAN_FEATURE=y \
	CONFIG_RT_FIRST_IF_RF_OFFSET=0x0 \
	CONFIG_RT_SECOND_IF_RF_OFFSET=0x0 \
	CONFIG_RT_THIRD_IF_RF_OFFSET=0x0

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	tar -xJf $(DL_DIR)/$(PKG_SOURCE) -C $(PKG_BUILD_DIR)
	$(Build/Patch)
	$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),mkdir -p $(PKG_BUILD_DIR)/hg_airoha_rx; $(CP) ./experimental/airoha-rx/Makefile ./experimental/airoha-rx/*.c ./experimental/airoha-rx/*.h $(PKG_BUILD_DIR)/hg_airoha_rx/)
	$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),mkdir -p $(PKG_BUILD_DIR)/mt_wifi/embedded/include/hg_airoha; $(CP) ./experimental/airoha-rx/*.h $(PKG_BUILD_DIR)/mt_wifi/embedded/include/hg_airoha/; $(CP) ./experimental/vendor/*.c $(PKG_BUILD_DIR)/mt_wifi/embedded/common/)
endef

define Build/Compile
	+$(if $(filter y,$(CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT)),$(MAKE) -C "$(LINUX_DIR)" $(KERNEL_MAKE_FLAGS) M="$(PKG_BUILD_DIR)/hg_airoha_rx" modules,:)
	+$(MAKE) $(MTWIFI_MAKE_OPTS) modules
endef

define KernelPackage/mtwifi-an7581/install
	$(INSTALL_DIR) $(1)/lib/firmware
	$(INSTALL_DIR) $(1)/etc/uci-defaults
	$(INSTALL_DIR) $(1)/usr/libexec $(1)/usr/sbin
	$(INSTALL_BIN) ./files/hg-wifi-offload-preflight $(1)/usr/libexec/hg-wifi-offload-preflight
	$(INSTALL_BIN) ./files/hg-wifi-offload-diag $(1)/usr/sbin/hg-wifi-offload-diag
	$(INSTALL_BIN) ./files/10-mt7916-vendor-eeprom $(1)/etc/uci-defaults/
	$(CP) $(PKG_BUILD_DIR)/bin/mt7916/rebb/WIFI_RAM_CODE_MT7916.bin $(1)/lib/firmware/
	$(CP) $(PKG_BUILD_DIR)/bin/mt7916/rebb/mt7916_patch_e1_hdr.bin $(1)/lib/firmware/
	$(CP) $(PKG_BUILD_DIR)/bin/mt7916/rebb/7916_WACPU_RAM_CODE_release.bin $(1)/lib/firmware/
endef

$(eval $(call KernelPackage,mtwifi-an7581))
