#include <Wire.h>
#include <WiFi.h>
#include <WebServer.h>
#include <Preferences.h>

// ================= CẤU HÌNH =================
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
// ============================================

const uint8_t relayPins[3] = {RELAY1_PIN, RELAY2_PIN, RELAY3_PIN};
bool relayState[3] = {false, false, false};

bool sht30OK = false;
bool bh1750OK = false;
uint32_t lastRead = 0;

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

void beep(uint16_t ms, uint8_t times = 1) {
  for (uint8_t i = 0; i < times; i++) {
    buzzerOn();
    delay(ms);
    buzzerOff();
    if (i < times - 1) delay(ms);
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


const char PAGE[] PROGMEM = R"HTML(<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Hệ thống quản lí lớp học thông minh</title><style>*{box-sizing:border-box}body{margin:0;background:#eef2f7;color:#172b45;font:16px system-ui}header{background:#15365a;color:white;padding:24px}main{max-width:1050px;margin:auto;padding:20px}h1{font-size:24px;margin:0}h2{font-size:19px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:14px}.card,section{background:white;border:1px solid #dce3ec;border-radius:12px;padding:18px;margin-bottom:14px}.value{font-size:32px;font-weight:700}small{color:#64748b}button{background:#175b91;color:white;border:0;border-radius:7px;padding:11px 16px;cursor:pointer}button:disabled{opacity:.4}input,select{width:100%;padding:9px;border:1px solid #b8c6d6;border-radius:6px;margin:5px 0 12px}label{display:block} .on{color:#087b48}.off{color:#64748b}</style><header><h1>HỆ THỐNG QUẢN LÍ LỚP HỌC THÔNG MINH</h1><div>ESP32 · Giám sát và điều khiển</div></header><main><p id="status">Đang kết nối...</p><div class="grid"><div class="card">Nhiệt độ<div class="value" id="temp">--</div></div><div class="card">Độ ẩm<div class="value" id="hum">--</div></div><div class="card">Độ rọi<div class="value" id="lux">--</div></div><div class="card">Sĩ số (nhập tay)<div class="value" id="people">--</div></div></div><section><h2>Điều khiển thiết bị</h2><p>Chế độ: <b id="mode">--</b></p><button onclick="post('/mode',{auto:1})">Tự động</button> <button onclick="post('/mode',{auto:0})">Thủ công</button><div class="grid" id="devices"></div><button onclick="post('/beep',{})">Kiểm tra Buzzer</button></section><section><h2>Cấu hình ngưỡng điều khiển</h2><form id="cfg"><div class="grid"><label>Đèn bật dưới (lux)<input name="lon" type="number" required></label><label>Đèn tắt từ (lux)<input name="loff" type="number" required></label><label>Quạt bật (°C)<input name="fon" type="number" step="0.1" required></label><label>Quạt tắt (°C)<input name="foff" type="number" step="0.1" required></label><label>Máy lạnh bật (°C)<input name="con" type="number" step="0.1" required></label><label>Máy lạnh tắt (°C)<input name="coff" type="number" step="0.1" required></label><label>Sĩ số nhập tay<input name="n" type="number" min="0" max="200" required></label><label>Chờ tắt khi vắng (giây)<input name="wait" type="number" min="0" max="3600" required></label></div><button>Lưu cấu hình</button></form><p><small>Độ ẩm chỉ giám sát. Sĩ số chưa kết nối AI. Trạng thái relay là lệnh điều khiển, không phải phản hồi tải. Máy lạnh có khóa bật lại 180 giây tối thiểu.</small></p></section></main><script>let init=false;const el=id=>document.getElementById(id);async function post(url,data){try{let r=await fetch(url,{method:'POST',body:new URLSearchParams(data)});if(!r.ok)throw Error(await r.text());await refresh()}catch(e){alert(e.message)}}async function refresh(){try{let r=await fetch('/state',{cache:'no-store'});if(!r.ok)throw Error();let s=await r.json();el('status').textContent='Đã kết nối · '+(s.valid?'Cảm biến bình thường':'Lỗi cảm biến / đang khởi tạo');for(let [k,u] of [['temp',' °C'],['hum',' %'],['lux',' lx']])el(k).textContent=s[k]==null?'--':s[k].toFixed(1)+u;el('people').textContent=s.n;el('mode').textContent=s.auto?'Tự động':'Thủ công';el('devices').innerHTML=['Đèn','Quạt','Máy lạnh'].map((x,i)=>`<div class="card">${x}<p class="${s.r[i]?'on':'off'}">${s.r[i]?'BẬT':'TẮT'}</p><button ${s.auto?'disabled':''} onclick="post('/relay',{i:${i},on:${s.r[i]?0:1}})"> ${s.r[i]?'Tắt':'Bật'}</button></div>`).join('');if(!init){for(let x of el('cfg').elements)if(x.name)x.value=s[x.name];init=true}}catch(e){el('status').textContent='Mất kết nối ESP32';el('devices').querySelectorAll('button').forEach(b=>b.disabled=true)}}el('cfg').onsubmit=async e=>{e.preventDefault();await post('/config',Object.fromEntries(new FormData(e.target)))};refresh();setInterval(refresh,2000);</script></html>)HTML";

WebServer server(80);
Preferences prefs;
float temp=0, hum=0, lux=0;
bool tv=false, lv=false, automatic=false;
float lon=300, loff=400, fon=26, foff=25, con=30, coff=27;
int n=0, waitSec=300;
uint32_t emptySince=0, acOff=0;
const char* AP_SSID="SmartClassroom";
const char* AP_PASS="Classroom2026"; // Doi mat khau truoc khi su dung
const char* WEB_USER="admin";
const char* WEB_PASS="admin123";
bool auth(){if(server.authenticate(WEB_USER,WEB_PASS))return true;server.requestAuthentication();return false;}
void drive(int i,bool on){if(relayState[i]==on)return;if(i==2 && on && millis()-acOff<180000UL)return;setRelay(i,on);if(i==2&&!on)acOff=millis();}
void allOff(){for(int i=0;i<3;i++)drive(i,false);}
void control(){if(!automatic)return;if(n==0){if(millis()-emptySince>=uint32_t(waitSec)*1000UL)allOff();return;}if(!lv)drive(0,false);else if(lux<lon)drive(0,true);else if(lux>=loff)drive(0,false);if(!tv){drive(1,false);drive(2,false);return;}bool cool=relayState[2]?temp>coff:temp>=con;drive(2,cool);drive(1,!relayState[2]&&(relayState[1]?temp>foff:temp>=fon));}
String num(float v,bool ok=true){return ok?String(v,2):String("null");}
void state(){if(!auth())return;String j="{\"temp\":"+num(temp,tv)+",\"hum\":"+num(hum,tv)+",\"lux\":"+num(lux,lv)+",\"valid\":"+String(tv&&lv?"true":"false")+",\"auto\":"+String(automatic?"true":"false")+",\"n\":"+String(n)+",\"wait\":"+String(waitSec)+",\"lon\":"+num(lon)+",\"loff\":"+num(loff)+",\"fon\":"+num(fon)+",\"foff\":"+num(foff)+",\"con\":"+num(con)+",\"coff\":"+num(coff)+",\"r\":["+String(relayState[0]?1:0)+","+String(relayState[1]?1:0)+","+String(relayState[2]?1:0)+"]}";server.sendHeader("Cache-Control","no-store");server.send(200,"application/json",j);}
bool readArg(const char* k,float &v){if(!server.hasArg(k))return false;String s=server.arg(k);char* end;v=strtof(s.c_str(),&end);return end!=s.c_str()&&*end==0&&isfinite(v);}
void config(){if(!auth())return;float a,b,c,d,e,f,g,h;if(!readArg("lon",a)||!readArg("loff",b)||!readArg("fon",c)||!readArg("foff",d)||!readArg("con",e)||!readArg("coff",f)||!readArg("n",g)||!readArg("wait",h)||a<0||b<=a||b>54612||d<10||c<=d||f<c||e<=f||e>45||g<0||g>200||g!=int(g)||h<0||h>3600||h!=int(h)){server.send(400,"text/plain","Nguong khong hop le");return;}lon=a;loff=b;fon=c;foff=d;con=e;coff=f;if(n!=0&&g==0)emptySince=millis();n=int(g);waitSec=int(h);prefs.putFloat("lon",lon);prefs.putFloat("loff",loff);prefs.putFloat("fon",fon);prefs.putFloat("foff",foff);prefs.putFloat("con",con);prefs.putFloat("coff",coff);prefs.putInt("wait",waitSec);control();server.send(200,"text/plain","OK");}
void setup(){for(int i=0;i<3;i++){digitalWrite(relayPins[i],RELAY_ACTIVE_HIGH?LOW:HIGH);pinMode(relayPins[i],OUTPUT);}pinMode(BUZZER_PIN,OUTPUT);buzzerOff();Serial.begin(115200);Wire.begin(I2C_SDA,I2C_SCL);Wire.setClock(100000);bh1750OK=bh1750Init();prefs.begin("classroom",false);lon=prefs.getFloat("lon",300);loff=prefs.getFloat("loff",400);fon=prefs.getFloat("fon",26);foff=prefs.getFloat("foff",25);con=prefs.getFloat("con",30);coff=prefs.getFloat("coff",27);waitSec=prefs.getInt("wait",300);acOff=emptySince=millis();WiFi.mode(WIFI_AP);WiFi.softAP(AP_SSID,AP_PASS);Serial.println(WiFi.softAPIP());server.on("/",HTTP_GET,[]{if(auth())server.send_P(200,"text/html; charset=utf-8",PAGE);});server.on("/state",HTTP_GET,state);server.on("/config",HTTP_POST,config);server.on("/mode",HTTP_POST,[]{if(!auth())return;String a=server.arg("auto");if(a!="0"&&a!="1"){server.send(400);return;}allOff();automatic=a=="1";if(n==0)emptySince=millis();control();server.send(200);});server.on("/relay",HTTP_POST,[]{if(!auth())return;String i=server.arg("i"),o=server.arg("on");if(automatic||(i!="0"&&i!="1"&&i!="2")||(o!="0"&&o!="1")){server.send(400);return;}int k=i.toInt();drive(k,o=="1");if(relayState[k]!=(o=="1")){server.send(409,"text/plain","May lanh dang trong thoi gian cho khoi dong lai");return;}server.send(200);});server.on("/beep",HTTP_POST,[]{if(!auth())return;beep(100);server.send(200);});server.begin();}
void loop(){server.handleClient();if(millis()-lastRead>=READ_INTERVAL_MS){lastRead=millis();tv=sht30Read(temp,hum);if(!bh1750OK)bh1750OK=bh1750Init();lv=bh1750OK&&bh1750Read(lux);if(!lv)bh1750OK=false;control();Serial.printf("T=%.2f RH=%.2f Lux=%.2f valid=%d/%d\n",temp,hum,lux,tv,lv);} }
