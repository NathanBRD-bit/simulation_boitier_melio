#!/usr/bin/env python3
"""
Pilote serie pour le kit STEVAL-25R200SA (lecteur NFC ST25R200).

Le kit expose un port COM virtuel (via le ST-LINK embarque). On dialogue avec
le firmware avec le "ST25R Protocol" : chaque message est une trame

    [0xAA] [longueur uint16] [command id uint16] [parametres...]

  - longueur = nombre d'octets a partir du command id (command id inclus)
  - entiers multi-octets en big-endian (MSB en premier)
  - a chaque requete correspond une reponse (command id requete + 1)

On reproduit la sequence haut niveau utilisee par le ST25R200 Eval GUI :
  rfalNfcInitialize -> rfalNfcDiscover -> (boucle) rfalNfcGetState
  -> rfalNfcGetDevicesFound -> rfalNfcDeactivate -> rfalNfcDiscover ...

Reference : Docs/ST25R_Protocol_Description.html (+ trames capturees dans le GUI).
"""

import struct
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    serial = None
    list_ports = None


HEADER = 0xAA

# --- Command IDs (requete). La reponse = requete + 1 ---
CMD_SYS_PING                 = 0xF000
CMD_SYS_GET_VERSION          = 0xF002

CMD_NFC_INITIALIZE           = 0x2000   # rfalNfcInitialize
CMD_NFC_DISCOVER             = 0x2002   # rfalNfcDiscover
CMD_NFC_GET_STATE            = 0x2004   # rfalNfcGetState
CMD_NFC_GET_DEVICES_FOUND    = 0x2006   # rfalNfcGetDevicesFound
CMD_NFC_DEACTIVATE           = 0x2010   # rfalNfcDeactivate

# --- Etats rfalNfcState (valeurs vues dans le GUI) ---
STATE_POLL_SELECT = 12     # plusieurs tags : en attente de selection
STATE_ACTIVATED   = 30     # 0x1E : un tag est active

# --- Types rfalNfcDevType ---
DEV_TYPE_NFCA   = 0
DEV_TYPE_NFCB   = 1
DEV_TYPE_NFCF   = 2
DEV_TYPE_NFCV   = 3
DEV_TYPE_ST25TB = 4

RET_NONE = 0  # RFAL_ERR_NONE


class ST25RError(Exception):
    pass


def build_discover_param(dev_limit=5):
    """
    Construit le bloc serRfalNfcDiscoverParam (167 octets) avec les memes
    valeurs que celles capturees dans le GUI ST25R200, en rendant juste
    'devLimit' configurable.

    techs2Find = 0x002B  ->  NFC-A + NFC-B + NFC-V + ST25TB
    """
    p = b""
    p += struct.pack(">I", 0x00000000)              # compMode (ISO)
    p += struct.pack(">H", 0x002B)                  # techs2Find (A|B|V|ST25TB)
    p += struct.pack(">H", 0x0000)                  # techs2Bail
    p += struct.pack(">H", 0x00C8)                  # totalDuration (200 ms)
    p += bytes([dev_limit & 0xFF])                  # devLimit
    p += struct.pack(">I", 0x000000FF)              # maxBR
    p += struct.pack(">I", 0x00000001)              # nfcfBR
    p += bytes(10)                                  # nfcid3
    p += bytes(48)                                  # GB
    p += bytes([0x00])                              # GBLen
    p += struct.pack(">I", 0x00000002)              # ap2pBR
    p += bytes([0x00])                              # p2pNfcaPrio
    p += struct.pack(">I", 0x00000008)              # isoDepFS
    p += bytes([0x03])                              # nfcDepLR
    p += bytes(17)                                  # lmConfigPA
    p += bytes(21)                                  # lmConfigPF
    p += bytes([0x00])                              # wakeupEnabled
    p += bytes([0x00])                              # wakeupConfigDefault
    p += bytes(36)                                  # wakeupConfig
    p += bytes([0x00])                              # wakeupPollBefore
    p += struct.pack(">H", 0x0000)                  # wakeupNPolls
    return p


class ST25R200:
    """Client serie haut niveau pour le lecteur ST25R200."""

    def __init__(self, port=None, baudrate=921600, timeout=0.5,
                 dev_limit=5, debug=False):
        if serial is None:
            raise ST25RError(
                "Le module 'pyserial' est requis. Installez-le avec :\n"
                "    pip install pyserial"
            )
        self.port = port or self.autodetect_port()
        if not self.port:
            raise ST25RError(
                "Aucun port serie trouve pour le lecteur. Branchez le kit "
                "STEVAL-25R200SA, fermez le ST25R200 Eval GUI (il garde le port "
                "occupe) et reessayez, ou precisez le port (ex: COM4)."
            )
        self.baudrate = baudrate
        self.timeout = timeout
        self.dev_limit = dev_limit
        self.debug = debug
        self.ser = None
        self._discover_param = build_discover_param(dev_limit)

    # ------------------------------------------------------------------ #
    # Detection / connexion
    # ------------------------------------------------------------------ #
    @staticmethod
    def autodetect_port():
        if list_ports is None:
            return None
        candidates = list(list_ports.comports())
        keywords = ("stlink", "st-link", "stmicro", "usb serial",
                    "serie usb", "serial device", "usb-serial")
        for p in candidates:
            desc = ((p.description or "") + " " + (p.manufacturer or "")).lower()
            if any(k in desc for k in keywords):
                return p.device
        if len(candidates) == 1:
            return candidates[0].device
        return None

    def open(self):
        self.ser = serial.Serial(
            self.port, self.baudrate,
            timeout=self.timeout, write_timeout=1.0,
        )
        time.sleep(0.1)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()
        return self

    def close(self):
        if self.ser and self.ser.is_open:
            try:
                self.nfc_deactivate()
            except Exception:
                pass
            self.ser.close()
        self.ser = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ #
    # Couche trame
    # ------------------------------------------------------------------ #
    def _build(self, cmd_id, payload=b""):
        body = struct.pack(">H", cmd_id) + payload
        return bytes([HEADER]) + struct.pack(">H", len(body)) + body

    def _read_exact(self, n):
        data = self.ser.read(n)
        if len(data) != n:
            raise ST25RError(
                f"Timeout lecture serie ({len(data)}/{n} octets). "
                "Le lecteur repond-il ? Verifiez le port et le baudrate."
            )
        return data

    def transact(self, cmd_id, payload=b""):
        """Envoie une requete, renvoie le 'data' de la reponse (sans cmd id)."""
        frame = self._build(cmd_id, payload)
        if self.debug:
            print(f"  -> {frame.hex(' ')}")
        self.ser.reset_input_buffer()
        self.ser.write(frame)

        deadline = time.time() + max(self.timeout, 0.5)
        while True:
            b = self.ser.read(1)
            if not b:
                raise ST25RError("Timeout : pas de reponse du lecteur (entete 0xAA absent).")
            if b[0] == HEADER:
                break
            if time.time() > deadline:
                raise ST25RError("Entete 0xAA introuvable dans la reponse.")

        length = struct.unpack(">H", self._read_exact(2))[0]
        body = self._read_exact(length)
        if self.debug:
            print(f"  <- AA {length:04x} {body.hex(' ')}")
        resp_id = struct.unpack(">H", body[:2])[0]
        data = body[2:]
        if resp_id != cmd_id + 1:
            raise ST25RError(
                f"Reponse inattendue : recu cmd id 0x{resp_id:04X}, "
                f"attendu 0x{cmd_id + 1:04X}."
            )
        return data

    @staticmethod
    def _ret_code(data):
        if len(data) < 2:
            return None
        return struct.unpack(">H", data[:2])[0]

    # ------------------------------------------------------------------ #
    # Diagnostics
    # ------------------------------------------------------------------ #
    def ping(self):
        self.transact(CMD_SYS_PING)
        return True

    def get_version(self):
        data = self.transact(CMD_SYS_GET_VERSION)
        try:
            vlen = struct.unpack(">H", data[:2])[0]
            text = data[2:2 + vlen].split(b"\x00")[0].decode("ascii", "replace")
            return text.strip()
        except Exception:
            return data.hex(" ")

    # ------------------------------------------------------------------ #
    # API NFC haut niveau (comme le GUI)
    # ------------------------------------------------------------------ #
    def nfc_initialize(self):
        data = self.transact(CMD_NFC_INITIALIZE)
        if self._ret_code(data) not in (RET_NONE, None):
            raise ST25RError("rfalNfcInitialize a echoue (lecteur branche ?).")

    def nfc_discover(self):
        self.transact(CMD_NFC_DISCOVER, self._discover_param)

    def nfc_get_state(self):
        data = self.transact(CMD_NFC_GET_STATE)
        if len(data) < 4:
            return -1
        return struct.unpack(">I", data[:4])[0]

    def nfc_get_devices_found(self):
        data = self.transact(CMD_NFC_GET_DEVICES_FOUND)
        return self._parse_devices_found(data)

    def nfc_deactivate(self, deact_type=0):
        self.transact(CMD_NFC_DEACTIVATE, struct.pack(">I", deact_type))

    # ------------------------------------------------------------------ #
    # Inventaire : un cycle complet de decouverte
    # ------------------------------------------------------------------ #
    def poll(self, discover_timeout=0.8, state_poll_interval=0.05):
        """Lance une decouverte et renvoie la liste des UID presents.

        On interroge GetState a un rythme modere (50 ms) : interroger trop vite
        affame la boucle interne du firmware et la decouverte n'aboutit jamais.
        """
        uids = []
        try:
            self.nfc_discover()
            time.sleep(state_poll_interval)  # laisse la decouverte demarrer
            deadline = time.time() + discover_timeout
            while time.time() < deadline:
                state = self.nfc_get_state()
                if state in (STATE_ACTIVATED, STATE_POLL_SELECT):
                    uids = self.nfc_get_devices_found()
                    break
                time.sleep(state_poll_interval)
        finally:
            try:
                self.nfc_deactivate()
            except ST25RError:
                pass
        return uids

    # ------------------------------------------------------------------ #
    # Parsing de la liste serFlatRfalNfcDevice
    # ------------------------------------------------------------------ #
    # Tailles serialisees des sous-structures (toujours toutes presentes) :
    #   nfcb  = sensbResLen(1) + sensbRes(13) + isSleep(1)            = 15
    #   nfcf  = sensfResLen(1) + sensfRes(19)                         = 20
    #   nfcv  = invRes(12) + isSleep(1)                               = 13
    #   st25tb= chipID(1) + uid(8) + isDeselected(1)                  = 10
    #   nfca  = type(4)+sensRes(2)+selRes(1)+nfcId1Len(2)+uid(n)+isSleep(1) = 10+n
    _SZ_NFCB, _SZ_NFCF, _SZ_NFCV, _SZ_ST25TB = 15, 20, 13, 10

    @classmethod
    def _parse_devices_found(cls, data):
        uids = []
        if len(data) < 4:
            return uids
        # ret(2) puis devCnt sur 2 octets (uint16, big-endian)
        dev_cnt = struct.unpack(">H", data[2:4])[0]
        off = 4
        for _ in range(dev_cnt):
            if off + 4 > len(data):
                break
            dtype = struct.unpack(">I", data[off:off + 4])[0]
            # sous-struct NFC-A juste apres 'type'
            nid_len_pos = off + 4 + 4 + 2 + 1            # type+sensRes+selRes
            if nid_len_pos + 2 > len(data):
                break
            nid_len = struct.unpack(">H", data[nid_len_pos:nid_len_pos + 2])[0]
            nfca_uid = data[nid_len_pos + 2: nid_len_pos + 2 + nid_len]
            nfca_size = 10 + nid_len

            nfcb_pos = off + 4 + nfca_size
            nfcf_pos = nfcb_pos + cls._SZ_NFCB
            nfcv_pos = nfcf_pos + cls._SZ_NFCF
            st25tb_pos = nfcv_pos + cls._SZ_NFCV

            nfcv_uid = data[nfcv_pos + 2: nfcv_pos + 10]          # apres RES_FLAG,DSFID
            st25tb_uid = data[st25tb_pos + 1: st25tb_pos + 9]

            if dtype == DEV_TYPE_NFCV:
                uid = nfcv_uid[::-1].hex().upper()   # NFC-V : LSB d'abord -> on inverse
            elif dtype == DEV_TYPE_ST25TB:
                uid = st25tb_uid[::-1].hex().upper()
            else:                                    # NFC-A (et types poll par defaut)
                uid = nfca_uid.hex().upper()

            if uid:
                uids.append(uid)

            off += 4 + nfca_size + cls._SZ_NFCB + cls._SZ_NFCF + cls._SZ_NFCV + cls._SZ_ST25TB
        return uids


if __name__ == "__main__":
    import sys
    port = sys.argv[1] if len(sys.argv) > 1 else None
    r = ST25R200(port=port, debug=True)
    print(f"Ouverture {r.port} @ {r.baudrate} ...")
    r.open()
    try:
        r.ping()
        print("Ping OK")
        print("Version firmware :", r.get_version())
        r.nfc_initialize()
        print("NFC initialise. Approchez un tag... (Ctrl+C pour arreter)")
        while True:
            tags = r.poll()
            print("Tags:", tags if tags else "(aucun)")
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        r.close()
