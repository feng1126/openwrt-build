/* Minimal iwinfo test ABI; the real shared library is compiled separately. */
#include <stdint.h>
#define IWINFO_BUFSIZE (24 * 1024)
#define IWINFO_ESSID_MAX_SIZE 32
#define IWINFO_BAND_24 1
#define IWINFO_BAND_5 2
#define IWINFO_BAND_6 4
#define IWINFO_OPMODE_MASTER 1
#define IWINFO_AUTH_OPEN 1
#define IWINFO_AUTH_SHARED 2
#define IWINFO_KMGMT_PSK 1
#define IWINFO_KMGMT_SAE 2
#define IWINFO_KMGMT_OWE 4
#define IWINFO_KMGMT_8021x 8
#define IWINFO_CIPHER_NONE 1
#define IWINFO_CIPHER_WEP40 2
#define IWINFO_CIPHER_WEP104 4
#define IWINFO_CIPHER_TKIP 8
#define IWINFO_CIPHER_CCMP 16
#define IWINFO_CIPHER_CCMP256 32
#define IWINFO_CIPHER_GCMP 64
#define IWINFO_CIPHER_GCMP256 128
struct iwinfo_hardware_id;
struct iwinfo_rate_entry {
 uint32_t rate; int8_t mcs;
 uint8_t is_40mhz:1,is_short_gi:1,is_ht:1,is_vht:1,is_he:1,is_eht:1;
 uint8_t he_gi,he_dcm,mhz,nss,mhz_hi,eht_gi;
};
struct iwinfo_assoclist_entry {
 uint8_t mac[6]; int8_t signal,signal_avg,noise;
 uint32_t inactive,connected_time,rx_packets,tx_packets;
 uint64_t rx_drop_misc;
 struct iwinfo_rate_entry rx_rate,tx_rate;
 uint64_t rx_bytes,tx_bytes;
 uint32_t tx_retries,tx_failed;
 uint8_t is_authorized:1,is_authenticated:1,is_wme:1;
};
struct iwinfo_crypto_entry {
 uint8_t enabled,wpa_version;
 uint16_t group_ciphers,pair_ciphers;
 uint8_t auth_suites,auth_algs;
};
struct iwinfo_scanlist_entry {
 uint8_t mac[6]; char ssid[33]; int mode;
 uint8_t band,channel; uint32_t mhz;
 uint8_t signal,quality,quality_max;
 struct iwinfo_crypto_entry crypto;
 uint8_t reserved[16];
};
