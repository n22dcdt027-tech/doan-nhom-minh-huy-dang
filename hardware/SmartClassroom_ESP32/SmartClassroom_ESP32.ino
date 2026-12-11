#include <Wire.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <WebServer.h>
#include <Preferences.h>

// ================= CẤU HÌNH PHẦN CỨNG (ESP32 thường - esp32dev) =================
#define RELAY1_PIN   12
#define RELAY2_PIN   14
#define RELAY3_PIN   27
#define BUZZER_PIN   26

#define I2C_SDA      21
#define I2C_SCL      22

#define RELAY_ACTIVE_HIGH  true    // false nếu module relay kích mức thấp
#define BUZZER_PASSIVE     false   // true nếu buzzer thụ động (cần phát tần số)
#define BUZZER_FREQ        2700

#define SHT30_ADDR   0x44
#define BH1750_ADDR  0x23

#define READ_INTERVAL_MS 2000

// ================= CẤU HÌNH MẠNG MẶC ĐỊNH =================
// Có thể điền sẵn SSID/mật khẩu Wi-Fi local tại đây hoặc cấu hình qua AP dự phòng SmartClassroom
#define DEFAULT_WIFI_SSID  ""
#define DEFAULT_WIFI_PASS  ""
#define MDNS_HOSTNAME      "smartclassroom"
// =========================================================

const uint8_t relayPins[3] = {RELAY1_PIN, RELAY2_PIN, RELAY3_PIN};
bool relayState[3] = {false, false, false};

bool sht30OK = false;
bool bh1750OK = false;
uint32_t lastRead = 0;

// Trạng thái Buzzer không chặn (non-blocking)
bool beepActive = false;
bool beepIsOn = false;
uint8_t beepRemaining = 0;
uint16_t beepDurationMs = 100;
uint32_t beepNextToggle = 0;

// ---------- Relay ----------
void setRelay(uint8_t idx, bool on) {
  relayState[idx] = on;
  digitalWrite(relayPins[idx], (on == RELAY_ACTIVE_HIGH) ? HIGH : LOW);
  Serial.printf("Relay %d (IO%d): %s\n", idx + 1, relayPins[idx], on ? "ON" : "OFF");
}

void setAllRelays(bool on) {
  for (uint8_t i = 0; i < 3; i++) setRelay(i, on);
}

// ---------- Buzzer ----------
void buzzerOn() {
  if (BUZZER_PASSIVE) tone(BUZZER_PIN, BUZZER_FREQ);
  else digitalWrite(BUZZER_PIN, HIGH);
}

void buzzerOff() {
  if (BUZZER_PASSIVE) noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);
}

void triggerBeep(uint16_t ms = 100, uint8_t times = 1) {
  if (ms < 20) ms = 20;
  if (ms > 2000) ms = 2000;
  if (times < 1) times = 1;
  if (times > 10) times = 10;

  beepDurationMs = ms;
  beepRemaining = times;
  beepActive = true;
  beepIsOn = true;
  buzzerOn();
  beepNextToggle = millis() + beepDurationMs;
}

void updateBuzzer() {
  if (!beepActive) return;
  if ((int32_t)(millis() - beepNextToggle) < 0) return;

  if (beepIsOn) {
    buzzerOff();
    beepIsOn = false;
    if (beepRemaining > 0) beepRemaining--;
    if (beepRemaining == 0) {
      beepActive = false;
    } else {
      beepNextToggle = millis() + beepDurationMs;
    }
  } else {
    buzzerOn();
    beepIsOn = true;
    beepNextToggle = millis() + beepDurationMs;
  }
}

// ---------- I2C ----------
void i2cScan() {
  Serial.println("Quet I2C...");
  uint8_t count = 0;
  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      Serial.printf("  Tim thay: 0x%02X", addr);
      if (addr == 0x44 || addr == 0x45) Serial.print("  (SHT30)");
      if (addr == 0x23 || addr == 0x5C) Serial.print("  (BH1750)");
      Serial.println();
      count++;
    }
  }
  if (count == 0) Serial.println("  Khong tim thay thiet bi nao! Kiem tra day/pull-up.");
}

bool i2cPresent(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

// ---------- SHT30 ----------
uint8_t sht30CRC(const uint8_t *data) {
  uint8_t crc = 0xFF;
  for (uint8_t i = 0; i < 2; i++) {
    crc ^= data[i];
    for (uint8_t b = 0; b < 8; b++)
      crc = (crc & 0x80) ? (crc << 1) ^ 0x31 : (crc << 1);
  }
  return crc;
}

bool sht30Read(float &tempC, float &hum) {
  // Single shot, high repeatability, no clock stretching
  Wire.beginTransmission(SHT30_ADDR);
  Wire.write(0x24);
  Wire.write(0x00);
  if (Wire.endTransmission() != 0) return false;

  delay(20);

  if (Wire.requestFrom((uint8_t)SHT30_ADDR, (uint8_t)6) != 6) return false;
  uint8_t d[6];
  for (uint8_t i = 0; i < 6; i++) d[i] = Wire.read();

  if (sht30CRC(&d[0]) != d[2] || sht30CRC(&d[3]) != d[5]) {
    Serial.println("SHT30: loi CRC");
    return false;
  }

  uint16_t rawT = (d[0] << 8) | d[1];
  uint16_t rawH = (d[3] << 8) | d[4];
  tempC = -45.0f + 175.0f * rawT / 65535.0f;
  hum   = 100.0f * rawH / 65535.0f;
  return true;
}

// ---------- BH1750 ----------
bool bh1750Init() {
  Wire.beginTransmission(BH1750_ADDR);
  Wire.write(0x01);                       // Power ON
  if (Wire.endTransmission() != 0) return false;

  Wire.beginTransmission(BH1750_ADDR);
  Wire.write(0x10);                       // Continuous H-resolution mode
  if (Wire.endTransmission() != 0) return false;

  delay(180);                             // thời gian đo đầu tiên
  return true;
}

bool bh1750Read(float &lux) {
  if (Wire.requestFrom((uint8_t)BH1750_ADDR, (uint8_t)2) != 2) return false;
  uint16_t raw = (Wire.read() << 8) | Wire.read();
  lux = raw / 1.2f;
  return true;
}


const char PAGE[] PROGMEM = R"HTML(<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Cứu Hộ Wi-Fi ESP32 - SmartClassroom</title><style>*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#172b45;font:16px system-ui}header{background:#15365a;color:white;padding:20px}main{max-width:560px;margin:auto;padding:18px}h1{font-size:21px;margin:0}h2{font-size:17px;margin-top:0}section{background:white;border:1px solid #dce3ec;border-radius:10px;padding:18px;margin-bottom:14px}small{color:#64748b;line-height:1.45;display:block}button{background:#175b91;color:white;border:0;border-radius:7px;padding:10px 16px;font-weight:600;cursor:pointer;width:100%}input{width:100%;padding:9px;border:1px solid #b8c6d6;border-radius:6px;margin:5px 0 12px}label{display:block;font-size:14px;font-weight:600}.pill{display:inline-block;background:#eef2f7;border:1px solid #cbd5e1;border-radius:999px;padding:4px 10px;font-size:13px;font-weight:600;margin-bottom:12px}</style><header><h1>ESP32 SMARTCLASSROOM · CỨU HỘ WI-FI</h1></header><main><section><div class="pill" id="netinfo">Đang kiểm tra trạng thái...</div><h2>Cài đặt Wi-Fi Local</h2><form id="wificfg"><label>Tên Wi-Fi 2.4 GHz<input name="ssid" required></label><label>Mật khẩu Wi-Fi<input name="pass" type="password"></label><button>Lưu Wi-Fi và Kết nối lại</button></form><small style="margin-top:12px">Trang này chỉ dùng để cấu hình Wi-Fi lần đầu hoặc cứu hộ khi mất mạng. Sau khi ESP32 kết nối Wi-Fi, hãy quản lý cảm biến, thiết bị, ngưỡng và Buzzer trực tiếp trên Webapp chính của hệ thống điểm danh.</small></section></main><script>const el=id=>document.getElementById(id);async function refresh(){try{let r=await fetch('/state',{cache:'no-store'});if(!r.ok)throw Error();let s=await r.json();el('netinfo').textContent=(s.sta_connected?'Đã nối Wi-Fi: ':'Điểm phát dự phòng: ')+(s.ip||'--')+' · '+(s.mdns||'smartclassroom')+'.local'}catch(e){el('netinfo').textContent='Mất kết nối ESP32'}}el('wificfg').onsubmit=async e=>{e.preventDefault();try{let r=await fetch('/wifi',{method:'POST',body:new URLSearchParams(new FormData(e.target))});if(!r.ok)throw Error(await r.text());alert('Đã lưu Wi-Fi! ESP32 đang khởi động lại. Hãy mở Webapp chính của hệ thống điểm danh.')}catch(err){alert(err.message)}};refresh();</script></html>)HTML";

WebServer server(80);
Preferences prefs;
float temp = 0, hum = 0, lux = 0;
bool tv = false, lv = false;
bool automatic = true;  // Mặc định khởi động ở chế độ Tự động
float lon = 300, loff = 400, fon = 26, foff = 25, con = 30, coff = 27;
int n = 0, waitSec = 300;
uint32_t emptySince = 0;

const char* AP_SSID = "SmartClassroom";
const char* AP_PASS = "Classroom2026"; // Doi mat khau truoc khi su dung
const char* WEB_USER = "admin";
const char* WEB_PASS = "admin123";

String wifiSsid = "";
String wifiPass = "";
bool mdnsStarted = false;

bool auth() {
  if (server.authenticate(WEB_USER, WEB_PASS)) return true;
  server.requestAuthentication();
  return false;
}

void drive(int i, bool on) {
  if (relayState[i] == on) return;
  setRelay(i, on);
}

void allOff() {
  for (int i = 0; i < 3; i++) drive(i, false);
}

void control() {
  if (!automatic) return;
  if (n == 0) {
    if (millis() - emptySince >= uint32_t(waitSec) * 1000UL) allOff();
    return;
  }
  if (!lv) drive(0, false);
  else if (lux < lon) drive(0, true);
  else if (lux >= loff) drive(0, false);

  if (!tv) {
    drive(1, false);
    drive(2, false);
    return;
  }
  bool cool = relayState[2] ? (temp > coff) : (temp >= con);
  drive(2, cool);
  drive(1, !relayState[2] && (relayState[1] ? (temp > foff) : (temp >= fon)));
}

String num(float v, bool ok = true) {
  return ok ? String(v, 2) : String("null");
}

void startMdnsIfConnected() {
  if (WiFi.status() == WL_CONNECTED && !mdnsStarted) {
    MDNS.end();
    if (MDNS.begin(MDNS_HOSTNAME)) {
      MDNS.addService("http", "tcp", 80);
      mdnsStarted = true;
      Serial.printf("mDNS bat: http://%s.local (IP: %s)\n", MDNS_HOSTNAME, WiFi.localIP().toString().c_str());
    }
  } else if (WiFi.status() != WL_CONNECTED) {
    mdnsStarted = false;
  }
}

void setupWiFi() {
  wifiSsid = prefs.getString("wifi_ssid", DEFAULT_WIFI_SSID);
  wifiPass = prefs.getString("wifi_pass", DEFAULT_WIFI_PASS);
  wifiSsid.trim();

  WiFi.setAutoReconnect(true);

  if (wifiSsid.length() > 0) {
    WiFi.mode(WIFI_STA);
    WiFi.begin(wifiSsid.c_str(), wifiPass.c_str());
    Serial.printf("Dang ket noi Wi-Fi STA: %s\n", wifiSsid.c_str());

    uint8_t tries = 0;
    while (WiFi.status() != WL_CONNECTED && tries < 24) {
      delay(500);
      tries++;
    }

    if (WiFi.status() == WL_CONNECTED) {
      Serial.print("Da ket noi Wi-Fi! IP STA: ");
      Serial.println(WiFi.localIP());
      startMdnsIfConnected();
      return;
    }

    Serial.println("Khong ket noi duoc STA sau 12s -> Ngat STA va bat AP du phong SmartClassroom");
    WiFi.disconnect(false, false);
    delay(100);
    WiFi.mode(WIFI_AP);
    WiFi.softAP(AP_SSID, AP_PASS);
    Serial.print("AP du phong IP: ");
    Serial.println(WiFi.softAPIP());
  } else {
    Serial.println("Chua cau hinh Wi-Fi STA -> Bat AP du phong SmartClassroom");
    WiFi.mode(WIFI_AP);
    WiFi.softAP(AP_SSID, AP_PASS);
    Serial.print("AP IP: ");
    Serial.println(WiFi.softAPIP());
  }
}

void state() {
  if (!auth()) return;
  String ipStr = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : WiFi.softAPIP().toString();
  String j = "{\"temp\":" + num(temp, tv) +
             ",\"hum\":" + num(hum, tv) +
             ",\"lux\":" + num(lux, lv) +
             ",\"valid\":" + String((tv && lv) ? "true" : "false") +
             ",\"auto\":" + String(automatic ? "true" : "false") +
             ",\"n\":" + String(n) +
             ",\"wait\":" + String(waitSec) +
             ",\"lon\":" + num(lon) +
             ",\"loff\":" + num(loff) +
             ",\"fon\":" + num(fon) +
             ",\"foff\":" + num(foff) +
             ",\"con\":" + num(con) +
             ",\"coff\":" + num(coff) +
             ",\"r\":[" + String(relayState[0] ? 1 : 0) + "," + String(relayState[1] ? 1 : 0) + "," + String(relayState[2] ? 1 : 0) + "]" +
             ",\"sta_connected\":" + String(WiFi.status() == WL_CONNECTED ? "true" : "false") +
             ",\"ip\":\"" + ipStr + "\"" +
             ",\"mdns\":\"" + String(MDNS_HOSTNAME) + "\"}";
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "application/json", j);
}

bool readArg(const char* k, float &v) {
  if (!server.hasArg(k)) return false;
  String s = server.arg(k);
  char* end;
  v = strtof(s.c_str(), &end);
  return end != s.c_str() && *end == 0 && isfinite(v);
}

void handleHeadcount() {
  if (!auth()) return;
  float rawN;
  if (!readArg("n", rawN) || rawN < 0 || rawN > 200 || rawN != int(rawN)) {
    server.send(400, "text/plain; charset=utf-8", "Sĩ số n không hợp lệ");
    return;
  }
  int newN = int(rawN);
  if (n != 0 && newN == 0) {
    emptySince = millis();
  }
  n = newN;
  control();
  server.send(200, "application/json", "{\"ok\":true,\"n\":" + String(n) + "}");
}

void config() {
  if (!auth()) return;
  float a, b, c, d, e, f, h;
  if (!readArg("lon", a) || !readArg("loff", b) || !readArg("fon", c) || !readArg("foff", d) ||
      !readArg("con", e) || !readArg("coff", f) || !readArg("wait", h) ||
      a < 0 || b <= a || b > 54612 || d < 10 || c <= d || f < c || e <= f || e > 45 ||
      h < 0 || h > 3600 || h != int(h)) {
    server.send(400, "text/plain; charset=utf-8", "Ngưỡng điều khiển không hợp lệ");
    return;
  }

  // Hỗ trợ tham số n tùy chọn (nếu form web cũ gửi lên)
  if (server.hasArg("n")) {
    float g;
    if (!readArg("n", g) || g < 0 || g > 200 || g != int(g)) {
      server.send(400, "text/plain; charset=utf-8", "Sĩ số không hợp lệ");
      return;
    }
    if (n != 0 && int(g) == 0) emptySince = millis();
    n = int(g);
  }

  lon = a; loff = b; fon = c; foff = d; con = e; coff = f;
  waitSec = int(h);
  prefs.putFloat("lon", lon);
  prefs.putFloat("loff", loff);
  prefs.putFloat("fon", fon);
  prefs.putFloat("foff", foff);
  prefs.putFloat("con", con);
  prefs.putFloat("coff", coff);
  prefs.putInt("wait", waitSec);
  control();
  server.send(200, "text/plain", "OK");
}

void handleWifiConfig() {
  if (!auth()) return;
  String newSsid = server.arg("ssid");
  String newPass = server.arg("pass");
  newSsid.trim();
  if (newSsid.length() == 0) {
    server.send(400, "text/plain; charset=utf-8", "Tên Wi-Fi không được để trống");
    return;
  }
  prefs.putString("wifi_ssid", newSsid);
  prefs.putString("wifi_pass", newPass);
  Serial.printf("Da luu Wi-Fi STA moi qua web: %s -> Dang khoi dong lai...\n", newSsid.c_str());
  server.sendHeader("Connection", "close");
  server.send(200, "text/plain", "OK");
  delay(800);
  ESP.restart();
}

void setup() {
  for (int i = 0; i < 3; i++) {
    pinMode(relayPins[i], OUTPUT);
    digitalWrite(relayPins[i], RELAY_ACTIVE_HIGH ? LOW : HIGH);
  }
  pinMode(BUZZER_PIN, OUTPUT);
  buzzerOff();
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== SmartClassroom ESP32 Booting ===");

  Wire.begin(I2C_SDA, I2C_SCL);
  Wire.setClock(100000);
  Wire.setTimeOut(50);
  bh1750OK = bh1750Init();

  prefs.begin("classroom", false);
  lon = prefs.getFloat("lon", 300);
  loff = prefs.getFloat("loff", 400);
  fon = prefs.getFloat("fon", 26);
  foff = prefs.getFloat("foff", 25);
  con = prefs.getFloat("con", 30);
  coff = prefs.getFloat("coff", 27);
  waitSec = prefs.getInt("wait", 300);

  automatic = true;
  emptySince = millis();

  setupWiFi();

  server.on("/", HTTP_GET, [] {
    if (auth()) server.send_P(200, "text/html; charset=utf-8", PAGE);
  });
  server.on("/state", HTTP_GET, state);
  server.on("/headcount", HTTP_POST, handleHeadcount);
  server.on("/config", HTTP_POST, config);
  server.on("/wifi", HTTP_POST, handleWifiConfig);
  server.on("/mode", HTTP_POST, [] {
    if (!auth()) return;
    String a = server.arg("auto");
    if (a != "0" && a != "1") {
      server.send(400, "text/plain; charset=utf-8", "Tham số chế độ không hợp lệ");
      return;
    }
    allOff();
    automatic = (a == "1");
    if (n == 0) emptySince = millis();
    control();
    server.send(200);
  });
  server.on("/relay", HTTP_POST, [] {
    if (!auth()) return;
    String i = server.arg("i"), o = server.arg("on");
    if (automatic || (i != "0" && i != "1" && i != "2") || (o != "0" && o != "1")) {
      server.send(400, "text/plain; charset=utf-8", automatic ? "Chỉ điều khiển được thiết bị ở chế độ Thủ công" : "Tham số thiết bị không hợp lệ");
      return;
    }
    int k = i.toInt();
    drive(k, o == "1");
    server.send(200);
  });
  server.on("/beep", HTTP_POST, [] {
    if (!auth()) return;
    uint16_t ms = server.hasArg("ms") ? uint16_t(server.arg("ms").toInt()) : 100;
    uint8_t times = server.hasArg("times") ? uint8_t(server.arg("times").toInt()) : 1;
    triggerBeep(ms, times);
    server.send(200);
  });
  server.begin();
}

void loop() {
  server.handleClient();
  updateBuzzer();
  startMdnsIfConnected();

  if (millis() - lastRead >= READ_INTERVAL_MS) {
    lastRead = millis();
    tv = sht30Read(temp, hum);
    if (!bh1750OK) bh1750OK = bh1750Init();
    lv = bh1750OK && bh1750Read(lux);
    if (!lv) bh1750OK = false;
    control();
    Serial.printf("T=%.2f RH=%.2f Lux=%.2f valid=%d/%d n=%d auto=%d\n", temp, hum, lux, tv, lv, n, automatic);
  }
}
