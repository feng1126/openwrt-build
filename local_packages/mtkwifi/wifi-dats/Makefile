include $(TOPDIR)/rules.mk

PKG_NAME:=wifi-dats
PKG_RELEASE:=2
PKG_LICENSE:=GPL-2.0

include $(INCLUDE_DIR)/package.mk

define Package/wifi-dats
  SECTION:=MTK Properties
  CATEGORY:=MTK Properties
  SUBMENU:=Drivers
  TITLE:=MTK WiFi l1 & l2 dat files for MT7916
endef

define Build/Compile
endef

define Package/wifi-dats/install
	$(INSTALL_DIR) $(1)/etc/wireless/mediatek
	$(INSTALL_DIR) $(1)/lib/upgrade/keep.d
	$(INSTALL_DATA) ./files/l1profile.dat $(1)/etc/wireless/l1profile.dat
	$(INSTALL_DATA) ./files/*.dat $(1)/etc/wireless/mediatek/
	$(INSTALL_DATA) ./files/wifi-dats.keep $(1)/lib/upgrade/keep.d/wifi-dats
endef

$(eval $(call BuildPackage,wifi-dats))
