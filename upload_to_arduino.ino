/*
  MagicWandPen_IoT.ino - USB serial IMU stream for the Arduino Nano 33 IoT (LSM6DS3).

  Line format, 115200 baud (same as the old sketch, so existing Python still parses it):
      ms,ax,ay,az,gx,gy,gz,mx,my,mz,btn,force
  ax..az in g, gx..gz in deg/s. mx,my,mz,btn,force are always 0 (no magnetometer,
  button or force sensor). Lines starting with '#' are status messages.

  Commands over serial:  r,<hz>  set output rate (104, 52, 26, 13, 8, ...)   i  print id
*/
#include <Arduino_LSM6DS3.h>

#define FW_VERSION "1.5-iot"
#define SENSOR_HZ  104            // LSM6DS3 output rate set by the library (not 100)

float sum[6] = {0};               // ax ay az gx gy gz
int   nAccum = 0;
int   decim  = 1;                 // SENSOR_HZ / output rate
String serialLine;

void resetAccum() {
  nAccum = 0;
  for (int k = 0; k < 6; k++) sum[k] = 0;
}

void printId() {
  if (!Serial) return;
  Serial.print("# MagicWandPen fw="); Serial.print(FW_VERSION);
  Serial.print(" imu=LSM6DS3 rate=");  Serial.println(SENSOR_HZ / decim);
  Serial.println("# ms,ax,ay,az,gx,gy,gz,mx,my,mz,btn,force");
}

void handleCommand(String cmd) {
  cmd.trim();
  if (cmd.startsWith("r,")) {
    int hz = cmd.substring(2).toInt();
    if (hz > 0 && hz <= SENSOR_HZ && (SENSOR_HZ % hz) == 0) {
      decim = SENSOR_HZ / hz;
      resetAccum();
    }
    printId();
  } else if (cmd == "i") {
    printId();
  }
}

void emitSample() {
  float n = (float)nAccum;
  String line;                    // build the whole line, send with ONE print
  line.reserve(100);
  line += String(millis());
  for (int k = 0; k < 3; k++) { line += ','; line += String(sum[k] / n, 4); }
  for (int k = 3; k < 6; k++) { line += ','; line += String(sum[k] / n, 2); }
  line += ",0,0,0,0,0\n";         // mx,my,mz,btn,force placeholders
  resetAccum();
  if (Serial) Serial.print(line);
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_BUILTIN, OUTPUT);
  unsigned long t0 = millis();
  while (!Serial && millis() - t0 < 2000) {}      // wait up to 2 s for a USB host

  if (!IMU.begin()) {
    while (true) {                                // fast blink = IMU not found
      digitalWrite(LED_BUILTIN, HIGH); delay(100);
      digitalWrite(LED_BUILTIN, LOW);  delay(100);
      if (Serial) Serial.println("# ERROR: IMU.begin() failed");
    }
  }
  digitalWrite(LED_BUILTIN, HIGH);                // LED on = running
  printId();
}

void loop() {
  while (Serial && Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n') { handleCommand(serialLine); serialLine = ""; }
    else if (serialLine.length() < 32) serialLine += ch;
  }

  if (IMU.accelerationAvailable() && IMU.gyroscopeAvailable()) {
    float ax, ay, az, gx, gy, gz;
    IMU.readAcceleration(ax, ay, az);
    IMU.readGyroscope(gx, gy, gz);
    sum[0] += ax; sum[1] += ay; sum[2] += az;
    sum[3] += gx; sum[4] += gy; sum[5] += gz;
    if (++nAccum >= decim) emitSample();
  }
}
