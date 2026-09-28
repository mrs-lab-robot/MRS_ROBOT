#include <Arduino.h>

#define BAUD_RATE                 2000000
#define ROW_COUNT                 16
#define COLUMN_COUNT              32

#define PIN_ADC_INPUT             A0
#define PIN_SHIFT_REGISTER_DATA   2
#define PIN_SHIFT_REGISTER_CLOCK  3
#define PIN_MUX_CHANNEL_0         4
#define PIN_MUX_CHANNEL_1         5
#define PIN_MUX_CHANNEL_2         6
#define PIN_MUX_CHANNEL_3         7
#define PIN_MUX_INHIBIT_0         8
#define PIN_MUX_INHIBIT_1         9

#define SET_SR_DATA_HIGH()        PORTD |= B00000100
#define SET_SR_DATA_LOW()         PORTD &= ~B00000100
#define SET_SR_CLK_HIGH()         PORTD |= B00001000
#define SET_SR_CLK_LOW()          PORTD &= ~B00001000

#define ROWS_PER_MUX              16
#define MUX_COUNT                 1
#define CHANNEL_PINS_PER_MUX      4
#define SAMPLE_COUNT              1

#ifndef cbi
#define cbi(sfr, bit) (_SFR_BYTE(sfr) &= ~_BV(bit))
#endif

#ifndef sbi
#define sbi(sfr, bit) (_SFR_BYTE(sfr) |= _BV(bit))
#endif

int current_enabled_mux = MUX_COUNT - 1;
uint16_t frameID = 0;

void setADCToFastMode()
{
  sbi(ADCSRA, ADPS2);
  cbi(ADCSRA, ADPS1);
  cbi(ADCSRA, ADPS0);
}

void setRow(int row_number)
{
  if ((row_number % ROWS_PER_MUX) == 0)
  {
    digitalWrite(PIN_MUX_INHIBIT_0 + current_enabled_mux, HIGH);
    current_enabled_mux++;
    if (current_enabled_mux >= MUX_COUNT)
    {
      current_enabled_mux = 0;
    }
    digitalWrite(PIN_MUX_INHIBIT_0 + current_enabled_mux, LOW);
  }

  for (int i = 0; i < CHANNEL_PINS_PER_MUX; i++)
  {
    if (bitRead(row_number, i))
      digitalWrite(PIN_MUX_CHANNEL_0 + i, HIGH);
    else
      digitalWrite(PIN_MUX_CHANNEL_0 + i, LOW);
  }
}

void shiftColumn(bool is_first)
{
  if (is_first) SET_SR_DATA_HIGH();
  SET_SR_CLK_HIGH();
  SET_SR_CLK_LOW();
  if (is_first) SET_SR_DATA_LOW();
}

inline void settleADC()
{
  analogRead(PIN_ADC_INPUT);   // 丢弃一次
}

uint16_t readADCFiltered()
{
  uint16_t sum = 0;
  for (uint8_t i = 0; i < SAMPLE_COUNT; i++)
  {
    sum += analogRead(PIN_ADC_INPUT);
  }
  return sum / SAMPLE_COUNT;
}

void sendFrameHeader()
{
  Serial.write(0xAA);
  Serial.write(0x55);
  Serial.write((uint8_t)(frameID & 0xFF));
  Serial.write((uint8_t)((frameID >> 8) & 0xFF));
}

void scanAndSendFrame()
{
  // 帧缓冲：4字节头 + 512像素×2字节
  static uint8_t buf[4 + ROW_COUNT * COLUMN_COUNT * 2];
  uint16_t idx = 0;

  buf[idx++] = 0xAA;
  buf[idx++] = 0x55;
  buf[idx++] = (uint8_t)(frameID & 0xFF);
  buf[idx++] = (uint8_t)(frameID >> 8);

  for (int row = 0; row < ROW_COUNT; row++)
  {
    setRow(row);
    shiftColumn(true);
    shiftColumn(false);
    delayMicroseconds(10);

    for (int col = 0; col < COLUMN_COUNT; col++)
    {
      uint16_t raw = readADCFiltered();
      buf[idx++] = (uint8_t)(raw & 0xFF);
      buf[idx++] = (uint8_t)(raw >> 8);
      if (col < COLUMN_COUNT - 1)
      {
        shiftColumn(false);
        delayMicroseconds(10);
      }
    }
  }

  Serial.write(buf, idx);
  frameID++;
}

void setup()
{
  Serial.begin(BAUD_RATE);

  pinMode(PIN_ADC_INPUT, INPUT);

  pinMode(PIN_SHIFT_REGISTER_DATA, OUTPUT);
  pinMode(PIN_SHIFT_REGISTER_CLOCK, OUTPUT);

  pinMode(PIN_MUX_CHANNEL_0, OUTPUT);
  pinMode(PIN_MUX_CHANNEL_1, OUTPUT);
  pinMode(PIN_MUX_CHANNEL_2, OUTPUT);
  pinMode(PIN_MUX_CHANNEL_3, OUTPUT);

  pinMode(PIN_MUX_INHIBIT_0, OUTPUT);
  pinMode(PIN_MUX_INHIBIT_1, OUTPUT);

  digitalWrite(PIN_MUX_INHIBIT_0, LOW);
  digitalWrite(PIN_MUX_INHIBIT_1, HIGH);

  SET_SR_DATA_LOW();
  SET_SR_CLK_LOW();

  setADCToFastMode();
  delay(200);
}

void loop()
{
  scanAndSendFrame();
}
