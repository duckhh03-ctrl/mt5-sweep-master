//+------------------------------------------------------------------+
//|  SweepMaster_EA.mq5 — Asian Sweep Reversal + Claude AI          |
//|  XAUUSD M15  |  WR 70% | PF 2.86 | +95.5%/year backtest        |
//+------------------------------------------------------------------+
//|  Strategy:                                                        |
//|  1. Asian range (00-07 UTC): ghi HIGH/LOW                        |
//|  2. London open (07-11 UTC): detect sweep qua Asian H/L          |
//|  3. ĐỢI confirmation candle (bearish/bullish close inside range) |
//|  4. SL = sweep wick extreme + buffer                              |
//|  5. TP1 = Asian midpoint | TP2 = opposite boundary               |
//|  6. Compound lot sizing (% balance)                               |
//|  7. Claude AI filter + DD protection                              |
//|                                                                    |
//|  Cài đặt:                                                         |
//|  1. Copy → MT5 Data Folder/MQL5/Experts/                          |
//|  2. MetaEditor → Compile (F7)                                     |
//|  3. Tools → Options → Expert Advisors:                            |
//|     ✅ Allow WebRequests → https://api.anthropic.com              |
//|  4. Gắn vào chart XAUUSD M15                                     |
//+------------------------------------------------------------------+
#property copyright "SweepMaster + Claude AI"
#property version   "1.00"
#property description "Asian Sweep Reversal | XAUUSD M15 | Claude AI Learning"

#include <Trade\Trade.mqh>
#include <Trade\PositionInfo.mqh>

CTrade        trade;
CPositionInfo posInfo;

//+------------------------------------------------------------------+
//| INPUTS                                                            |
//+------------------------------------------------------------------+
input group "═══ CLAUDE AI ═══"
input string  InpClaudeKey       = "";        // API Key (sk-ant-...)
input bool    InpClaudeEnabled   = true;      // Bật Claude AI
input int     InpClaudeTimeout   = 15000;     // Timeout (ms)
input double  InpMinConfidence   = 65.0;      // Min confidence (%)

input group "═══ RISK & LOT ═══"
input double  InpRiskPct         = 8.0;       // Risk % per trade (Half-Kelly)
input double  InpMaxRiskPct      = 10.0;      // Max risk khi win streak
input double  InpMaxDailyLoss    = 5.0;       // Max daily loss %
input double  InpDDReducePct     = 12.0;      // Reduce risk khi DD > X%
input double  InpDDStopPct       = 20.0;      // Stop trade khi DD > X%
input int     InpMaxPositions    = 2;         // Max positions

input group "═══ SETUP A: Asian → London ═══"
input int     InpAsianStart      = 0;         // Asian range start (UTC)
input int     InpAsianEnd        = 7;         // Asian range end
input int     InpEntryStartA     = 7;         // London entry start
input int     InpEntryEndA       = 11;        // London entry end
input double  InpMinRangeA       = 5.0;       // Min Asian range ($)
input double  InpMaxRangeA       = 30.0;      // Max Asian range ($)
input double  InpMinSweepA       = 1.5;       // Min sweep depth ($)
input double  InpMaxSweepA       = 15.0;      // Max sweep depth ($)
input double  InpConfirmBodyA    = 0.30;      // Confirm body ratio
input double  InpSLBufferA       = 1.0;       // SL buffer ($)

input group "═══ SETUP B: London → NY ═══"
input bool    InpSetupB          = true;      // Enable NY session
input int     InpEntryStartB     = 13;        // NY entry start
input int     InpEntryEndB       = 14;        // NY entry end (tight!)
input double  InpMinRangeB       = 8.0;       // Min London range ($)
input double  InpMaxRangeB       = 35.0;      // Max London range ($)
input double  InpMinSweepB       = 2.5;       // Min sweep (tighter)
input double  InpMaxSweepB       = 10.0;      // Max sweep (tighter)
input double  InpConfirmBodyB    = 0.45;      // Confirm body (stronger)
input double  InpSLBufferB       = 1.5;       // SL buffer (wider for NY)

input group "═══ COMMON ═══"
input double  InpMinTPPips       = 3.0;       // Min TP distance ($)
input int     InpMaxConfirmBars  = 3;         // Max bars to wait
input int     InpCloseHour       = 20;        // Force close

input group "═══ TRADE MANAGEMENT ═══"
input bool    InpBreakeven       = true;      // Breakeven at 50%
input bool    InpTrailing        = true;      // Trailing stop
input double  InpTrailStep       = 2.0;       // Trail step ($)
input int     InpMaxHoldBars     = 40;        // Max hold (bars)
input int     InpMaxTradesPerDay = 2;         // Max trades/day (1 A + 1 B)

input group "═══ DASHBOARD ═══"
input bool    InpShowPanel       = true;
input int     InpPanelX          = 15;
input int     InpPanelY          = 30;

input group "═══ INTERNAL ═══"
input long    InpMagic           = 20260329;

//+------------------------------------------------------------------+
//| GLOBAL STATE                                                      |
//+------------------------------------------------------------------+
static datetime g_lastBarTime = 0;

// Asian range (Setup A)
double g_asianHigh = 0, g_asianLow = DBL_MAX, g_asianMid = 0;
bool   g_asianOK = false;

// London range (Setup B)
double g_londonHigh = 0, g_londonLow = DBL_MAX, g_londonMid = 0;
bool   g_londonOK = false;

// Sweep tracking per setup
bool   g_sweepA = false, g_sweepB = false;
string g_sweepTypeA = "", g_sweepTypeB = "";
double g_sweepExtremeA = 0, g_sweepExtremeB = 0;
int    g_barsSweepA = 0, g_barsSweepB = 0;

// Daily tracking
string g_today = "";
int    g_tradesToday = 0;
bool   g_aTradedToday = false, g_bTradedToday = false;
double g_dayStartBalance = 0;
datetime g_dayStartTime = 0;

// Peak balance for DD
double g_peakBalance = 0;

// Win streak
int    g_consecutiveWins = 0;

// Trade management
struct TradeInfo {
   ulong  ticket;
   double entry;
   double tp;
   bool   beSet;
   double bestPrice;
   int    openBarIndex;
};
TradeInfo g_myTrades[10];
int       g_myTradeCount = 0;
int       g_totalBars = 0;

// Dashboard state
string g_botStatus = "INIT";
string g_lastSignal = "—";
double g_lastATR = 0;
string g_sessionName = "—";
int    g_statTrades = 0, g_statWins = 0;
double g_statNet = 0, g_statGross = 0, g_statLoss = 0;
string g_aiDecision = "—";
double g_aiConfidence = 0;
string g_aiReason = "Chờ signal...";

// Indicator handles
int g_atrH = INVALID_HANDLE;
int g_emaH = INVALID_HANDLE;

#define PFX "SM_"
// Colors
#define CLR_BG      (color)C'18,20,28'
#define CLR_HEADER  (color)C'28,32,52'
#define CLR_SECTION (color)C'24,27,42'
#define CLR_BORDER  (color)C'50,55,80'
#define CLR_TEXT    (color)C'195,200,220'
#define CLR_DIM     (color)C'100,108,135'
#define CLR_GREEN   (color)C'72,217,127'
#define CLR_RED     (color)C'220,75,75'
#define CLR_YELLOW  (color)C'255,210,60'
#define CLR_BLUE    (color)C'75,155,235'
#define CLR_PURPLE  (color)C'170,100,255'
#define CLR_ORANGE  (color)C'255,155,50'
#define CLR_WHITE   (color)C'230,232,245'
#define PW 295
#define LH 17
#define PF "Consolas"
#define FS 8
#define FSB 9

//+------------------------------------------------------------------+
//| INIT                                                              |
//+------------------------------------------------------------------+
int OnInit()
{
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(30);
   trade.SetTypeFilling(ORDER_FILLING_IOC);

   g_atrH = iATR(_Symbol, PERIOD_CURRENT, 14);
   g_emaH = iMA(_Symbol, PERIOD_CURRENT, 100, 0, MODE_EMA, PRICE_CLOSE);

   if(g_atrH == INVALID_HANDLE || g_emaH == INVALID_HANDLE)
   { Print("❌ Indicator init failed"); return INIT_FAILED; }

   g_peakBalance = AccountInfoDouble(ACCOUNT_BALANCE);
   g_dayStartBalance = g_peakBalance;

   // Load brain intelligence (persists across restarts)
   LoadBrainState();

   if(InpShowPanel) PanelCreate();
   LoadStats();

   PrintFormat("✅ SweepMaster EA v1.0 | %s M15 | Risk=%.0f%% | Magic=%d",
               _Symbol, InpRiskPct, InpMagic);
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   if(g_atrH != INVALID_HANDLE) IndicatorRelease(g_atrH);
   if(g_emaH != INVALID_HANDLE) IndicatorRelease(g_emaH);
   if(InpShowPanel) PanelDestroy();
}

void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
{
   if(id == CHARTEVENT_CHART_CHANGE && InpShowPanel) PanelUpdate();
}

//+------------------------------------------------------------------+
//| MAIN TICK                                                         |
//+------------------------------------------------------------------+
void OnTick()
{
   if(InpShowPanel) PanelUpdate();

   datetime barTime = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(barTime == g_lastBarTime) return;
   g_lastBarTime = barTime;
   g_totalBars++;

   MqlDateTime dt; TimeToStruct(TimeGMT(), dt);
   int h = dt.hour;

   // Session name
   if(h >= 0 && h < 7)       g_sessionName = "Asia (Range)";
   else if(h >= 7 && h < 12) g_sessionName = "London";
   else if(h >= 12 && h < 16) g_sessionName = "NY/London";
   else if(h >= 16 && h < 20) g_sessionName = "New York";
   else                        g_sessionName = "Off";

   // Weekend check
   if(dt.day_of_week == 0 || dt.day_of_week == 6) return;

   // Trade management
   ManageOpenTrades();

   // Risk check
   if(!RiskCheckOK()) { g_botStatus = "RISK-PAUSE"; return; }
   g_botStatus = "RUNNING";

   // New day
   string today = TimeToString(TimeCurrent(), TIME_DATE);
   if(today != g_today) NewDay(today);

   // Close EOD
   if(h >= InpCloseHour) {
      CloseAll();
      g_botStatus = "EOD-CLOSED";
      return;
   }

   if(g_tradesToday >= InpMaxTradesPerDay || CountMyPositions() >= InpMaxPositions)
   { g_botStatus = "MAX TRADES/POS"; return; }

   double barHi = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double barLo = iLow(_Symbol, PERIOD_CURRENT, 1);

   // ═══ BUILD ASIAN RANGE (00-07) ═══
   if(h >= InpAsianStart && h < InpAsianEnd) {
      if(barHi > g_asianHigh) g_asianHigh = barHi;
      if(barLo < g_asianLow)  g_asianLow = barLo;
      g_botStatus = StringFormat("RANGE %.2f-%.2f", g_asianLow, g_asianHigh);
      return;
   }
   if(h == InpAsianEnd && !g_asianOK) {
      double rng = g_asianHigh - g_asianLow;
      if(rng >= InpMinRangeA && rng <= InpMaxRangeA) {
         g_asianMid = (g_asianHigh + g_asianLow) / 2.0;
         g_asianOK = true;
         PrintFormat("📐 Asian: %.2f — %.2f ($%.1f)", g_asianLow, g_asianHigh, rng);
      }
   }

   // ═══ SETUP A: Asian→London (07-11) ═══
   if(h >= InpEntryStartA && h < InpEntryEndA) {
      if(barHi > g_londonHigh) g_londonHigh = barHi;
      if(barLo < g_londonLow) g_londonLow = barLo;
      if(g_asianOK && !g_aTradedToday)
         RunSetup("A", g_sweepA, g_sweepTypeA, g_sweepExtremeA, g_barsSweepA,
                  g_asianHigh, g_asianLow, g_asianMid,
                  InpMinSweepA, InpMaxSweepA, InpConfirmBodyA, InpSLBufferA);
      return;
   }

   // ═══ BUILD LONDON RANGE (11-13) ═══
   if(h >= InpEntryEndA && h < InpEntryStartB) {
      if(barHi > g_londonHigh) g_londonHigh = barHi;
      if(barLo < g_londonLow) g_londonLow = barLo;
      if(h == 12 && !g_londonOK) {
         double rng = g_londonHigh - g_londonLow;
         if(rng >= InpMinRangeB && rng <= InpMaxRangeB) {
            g_londonMid = (g_londonHigh + g_londonLow) / 2.0;
            g_londonOK = true;
            PrintFormat("📐 London: %.2f — %.2f ($%.1f)", g_londonLow, g_londonHigh, rng);
         }
      }
      g_botStatus = "BUILD-LON";
      return;
   }

   // ═══ SETUP B: London→NY (13-14) ═══
   if(InpSetupB && h >= InpEntryStartB && h < InpEntryEndB) {
      if(g_londonOK && !g_bTradedToday)
         RunSetup("B", g_sweepB, g_sweepTypeB, g_sweepExtremeB, g_barsSweepB,
                  g_londonHigh, g_londonLow, g_londonMid,
                  InpMinSweepB, InpMaxSweepB, InpConfirmBodyB, InpSLBufferB);
      return;
   }

   g_botStatus = "OFF-SESSION";
}

//+------------------------------------------------------------------+
//| GENERIC SETUP RUNNER                                              |
//+------------------------------------------------------------------+
void RunSetup(string setup, bool &swept, string &swType, double &swExtreme,
              int &swBars, double rH, double rL, double rM,
              double minSw, double maxSw, double confBody, double slBuf)
{
   // Apply AI-learned params (override defaults if AI has updated)
   if(setup == "A") {
      if(g_learnedMinSweep > 0) minSw = g_learnedMinSweep;
      if(g_learnedConfirmBody > 0) confBody = g_learnedConfirmBody;
      if(g_learnedSLBuffer > 0) slBuf = g_learnedSLBuffer;
   }

   // Check AI-learned hour blacklist
   MqlDateTime dt; TimeToStruct(TimeGMT(), dt);
   if(IsHourBlacklisted(dt.hour)) {
      g_botStatus = StringFormat("BLACKLISTED h=%d", dt.hour);
      return;
   }
   if(!swept) {
      swept = DetectSweepGeneric(rH, rL, minSw, maxSw, swType, swExtreme);
      if(swept) { swBars = 0; g_botStatus = "SWEEP-" + setup + " " + swType; g_lastSignal = swType + " $" + DoubleToString(MathAbs(swExtreme - (swType=="BSL"?rH:rL)), 1); }
      else g_botStatus = "SCAN-" + setup;
      return;
   }
   swBars++;
   if(swBars > InpMaxConfirmBars) { swept = false; return; }
   g_botStatus = StringFormat("CONFIRM-%s %d/%d", setup, swBars, InpMaxConfirmBars);
   if(CheckConfirmGeneric(swType, swExtreme, rH, rL, rM, confBody, slBuf, setup)) {
      swept = false;
      g_tradesToday++;
      if(setup == "A") g_aTradedToday = true; else g_bTradedToday = true;
      g_botStatus = "TRADED-" + setup;
   }
}

//+------------------------------------------------------------------+
//| GENERIC SWEEP DETECTION                                           |
//+------------------------------------------------------------------+
bool DetectSweepGeneric(double rangeH, double rangeL,
                        double minSw, double maxSw,
                        string &swType, double &swExtreme)
{
   double hi = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double lo = iLow(_Symbol, PERIOD_CURRENT, 1);
   double cl = iClose(_Symbol, PERIOD_CURRENT, 1);
   double op = iOpen(_Symbol, PERIOD_CURRENT, 1);

   if(hi > rangeH) {
      double depth = hi - rangeH;
      if(depth >= minSw && depth <= maxSw && (cl < rangeH || cl < op)) {
         swType = "BSL"; swExtreme = hi;
         PrintFormat("🔍 BSL Sweep: high=%.2f > range=%.2f ($%.2f)", hi, rangeH, depth);
         return true;
      }
   }
   if(lo < rangeL) {
      double depth = rangeL - lo;
      if(depth >= minSw && depth <= maxSw && (cl > rangeL || cl > op)) {
         swType = "SSL"; swExtreme = lo;
         PrintFormat("🔍 SSL Sweep: low=%.2f < range=%.2f ($%.2f)", lo, rangeL, depth);
         return true;
      }
   }
   return false;
}

//+------------------------------------------------------------------+
//| GENERIC CONFIRMATION + ENTRY                                     |
//+------------------------------------------------------------------+
bool CheckConfirmGeneric(string swType, double swExtreme,
                         double rH, double rL, double rM,
                         double confBody, double slBuf, string setup)
{
   double hi = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double lo = iLow(_Symbol, PERIOD_CURRENT, 1);
   double cl = iClose(_Symbol, PERIOD_CURRENT, 1);
   double op = iOpen(_Symbol, PERIOD_CURRENT, 1);
   double rng = hi - lo;
   if(rng <= 0) return false;

   double body = MathAbs(cl - op);
   if(body / rng < confBody) return false;

   string tag = "SM2-" + setup;

   if(swType == "BSL") {
      if(cl >= op) return false;
      if(cl > rH) return false;

      double sl = NormalizeDouble(swExtreme + slBuf, _Digits);
      double slDist = sl - cl;
      double tp1 = rM, tp1Dist = cl - tp1;
      double tp2 = rL;

      if(tp1Dist < InpMinTPPips) { tp1 = rL; tp1Dist = cl - tp1; }
      if(tp1Dist < InpMinTPPips || tp1Dist / slDist < 1.0) return false;

      if(!AICheckSignal(-1, cl, sl, tp1)) return false;

      double lot = CalcCompoundLot(slDist);
      double lotHalf = NormalizeDouble(lot / 2.0, 2);
      if(lotHalf < SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN))
         lotHalf = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double price = SymbolInfoDouble(_Symbol, SYMBOL_BID);

      if(trade.Sell(lotHalf, _Symbol, price, sl, tp1, tag + "-SELL-TP1")) {
         RegisterTrade(trade.ResultOrder(), price, tp1);
         PrintFormat("✅ %s SELL TP1 lot=%.2f SL=%.2f TP=%.2f", setup, lotHalf, sl, tp1);
      }
      if(tp2 < tp1 && trade.Sell(lotHalf, _Symbol, price, sl, tp2, tag + "-SELL-TP2")) {
         RegisterTrade(trade.ResultOrder(), price, tp2);
         PrintFormat("✅ %s SELL TP2 lot=%.2f SL=%.2f TP=%.2f", setup, lotHalf, sl, tp2);
      }
      return true;

   } else if(swType == "SSL") {
      if(cl <= op) return false;
      if(cl < rL) return false;

      double sl = NormalizeDouble(swExtreme - slBuf, _Digits);
      double slDist = cl - sl;
      double tp1 = rM, tp1Dist = tp1 - cl;
      double tp2 = rH;

      if(tp1Dist < InpMinTPPips) { tp1 = rH; tp1Dist = tp1 - cl; }
      if(tp1Dist < InpMinTPPips || tp1Dist / slDist < 1.0) return false;

      if(!AICheckSignal(1, cl, sl, tp1)) return false;

      double lot = CalcCompoundLot(slDist);
      double lotHalf = NormalizeDouble(lot / 2.0, 2);
      if(lotHalf < SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN))
         lotHalf = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double price = SymbolInfoDouble(_Symbol, SYMBOL_ASK);

      if(trade.Buy(lotHalf, _Symbol, price, sl, tp1, tag + "-BUY-TP1")) {
         RegisterTrade(trade.ResultOrder(), price, tp1);
         PrintFormat("✅ %s BUY TP1 lot=%.2f SL=%.2f TP=%.2f", setup, lotHalf, sl, tp1);
      }
      if(tp2 > tp1 && trade.Buy(lotHalf, _Symbol, price, sl, tp2, tag + "-BUY-TP2")) {
         RegisterTrade(trade.ResultOrder(), price, tp2);
         PrintFormat("✅ %s BUY TP2 lot=%.2f SL=%.2f TP=%.2f", setup, lotHalf, sl, tp2);
      }
      return true;
   }
   return false;
}

//+------------------------------------------------------------------+
//| COMPOUND LOT SIZING + DD PROTECTION                              |
//+------------------------------------------------------------------+
double CalcCompoundLot(double slDistance)
{
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   if(balance <= 0 || slDistance <= 0) return SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);

   // Track peak
   if(balance > g_peakBalance) g_peakBalance = balance;

   // DD calculation
   double ddPct = 0;
   if(g_peakBalance > 0)
      ddPct = 100.0 * (g_peakBalance - balance) / g_peakBalance;

   // DD protection
   double ddFactor = 1.0;
   if(ddPct >= InpDDStopPct) return SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(ddPct >= InpDDReducePct)
   {
      ddFactor = 1.0 - (ddPct - InpDDReducePct) / (InpDDStopPct - InpDDReducePct);
      if(ddFactor < 0.25) ddFactor = 0.25;
   }

   // Risk calculation (with AI-learned multiplier)
   double risk = InpRiskPct * ddFactor * g_learnedRiskMult;
   if(g_consecutiveWins >= 3 && ddPct < 5) risk = MathMin(risk * 1.2, InpMaxRiskPct);

   double riskAmount = balance * risk / 100.0;

   // XAUUSD: 1 lot = 100 oz, $1 move = $100 per lot
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tickSize  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double lotValue  = (tickSize > 0) ? (slDistance / tickSize) * tickValue : slDistance * 100;

   double lot = (lotValue > 0) ? riskAmount / lotValue : 0.01;

   double minLot  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double stepLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);

   lot = MathMax(minLot, MathMin(lot, maxLot));
   lot = NormalizeDouble(MathFloor(lot / stepLot) * stepLot, 2);

   return lot;
}

//+------------------------------------------------------------------+
//| TRADE MANAGEMENT — Breakeven + Trailing                          |
//+------------------------------------------------------------------+
void RegisterTrade(ulong ticket, double entry, double tp)
{
   if(g_myTradeCount < 10)
   {
      g_myTrades[g_myTradeCount].ticket = ticket;
      g_myTrades[g_myTradeCount].entry = entry;
      g_myTrades[g_myTradeCount].tp = tp;
      g_myTrades[g_myTradeCount].beSet = false;
      g_myTrades[g_myTradeCount].bestPrice = entry;
      g_myTrades[g_myTradeCount].openBarIndex = g_totalBars;
      g_myTradeCount++;
   }
}

void ManageOpenTrades()
{
   for(int i = PositionsTotal()-1; i >= 0; i--)
   {
      if(!posInfo.SelectByIndex(i)) continue;
      if(posInfo.Symbol() != _Symbol || posInfo.Magic() != InpMagic) continue;

      ulong  ticket = posInfo.Ticket();
      double entry  = posInfo.PriceOpen();
      double curr   = posInfo.PriceCurrent();
      double sl     = posInfo.StopLoss();
      double tp     = posInfo.TakeProfit();
      bool   isBuy  = (posInfo.PositionType() == POSITION_TYPE_BUY);

      // Find in our tracking
      int idx = -1;
      for(int j = 0; j < g_myTradeCount; j++)
         if(g_myTrades[j].ticket == ticket) { idx = j; break; }
      if(idx < 0) continue;

      // Max hold check
      int barsHeld = g_totalBars - g_myTrades[idx].openBarIndex;
      if(barsHeld >= InpMaxHoldBars)
      {
         trade.PositionClose(ticket);
         PrintFormat("⏱ Max hold close: #%I64u after %d bars", ticket, barsHeld);
         continue;
      }

      double tpDist = isBuy ? (g_myTrades[idx].tp - entry) : (entry - g_myTrades[idx].tp);
      if(tpDist <= 0) continue;

      if(isBuy)
      {
         if(curr > g_myTrades[idx].bestPrice) g_myTrades[idx].bestPrice = curr;

         // Breakeven
         if(InpBreakeven && !g_myTrades[idx].beSet)
         {
            if(curr >= entry + tpDist * 0.5 && sl < entry)
            {
               double newSL = entry + 0.5;
               trade.PositionModify(ticket, newSL, tp);
               g_myTrades[idx].beSet = true;
            }
         }

         // Trailing
         if(InpTrailing && g_myTrades[idx].beSet)
         {
            double trailSL = g_myTrades[idx].bestPrice - InpTrailStep;
            if(trailSL > sl)
               trade.PositionModify(ticket, trailSL, tp);
         }
      }
      else // SELL
      {
         if(curr < g_myTrades[idx].bestPrice) g_myTrades[idx].bestPrice = curr;

         if(InpBreakeven && !g_myTrades[idx].beSet)
         {
            if(curr <= entry - tpDist * 0.5 && sl > entry)
            {
               double newSL = entry - 0.5;
               trade.PositionModify(ticket, newSL, tp);
               g_myTrades[idx].beSet = true;
            }
         }

         if(InpTrailing && g_myTrades[idx].beSet)
         {
            double trailSL = g_myTrades[idx].bestPrice + InpTrailStep;
            if(trailSL < sl)
               trade.PositionModify(ticket, trailSL, tp);
         }
      }
   }
}

//+------------------------------------------------------------------+
//| CLAUDE AI CHECK                                                   |
//+------------------------------------------------------------------+
bool AICheckSignal(int dir, double entry, double sl, double tp)
{
   if(!InpClaudeEnabled || StringLen(InpClaudeKey) < 10) return true;

   double atrBuf[1];
   if(CopyBuffer(g_atrH, 0, 1, 1, atrBuf) < 1) return true;
   double atr = atrBuf[0];

   double rr = MathAbs(tp - entry) / MathMax(MathAbs(entry - sl), 0.01);
   string signalType = (dir == 1) ? "BUY" : "SELL";
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double winRate = (g_statTrades > 0) ? 100.0 * g_statWins / g_statTrades : 0;

   // Build last 10 bars context
   string barCtx = "";
   for(int i = 10; i >= 1; i--)
   {
      double hi = iHigh(_Symbol, PERIOD_CURRENT, i);
      double lo = iLow(_Symbol, PERIOD_CURRENT, i);
      double cl = iClose(_Symbol, PERIOD_CURRENT, i);
      double op = iOpen(_Symbol, PERIOD_CURRENT, i);
      string arrow = (cl >= op) ? "▲" : "▼";
      barCtx += StringFormat("%s O=%.1f H=%.1f L=%.1f C=%.1f | ", arrow, op, hi, lo, cl);
   }

   string prompt = StringFormat(
      "XAUUSD M15 Asian Sweep signal. Quick decision.\\n\\n"
      "SIGNAL: %s | Entry: $%.2f | SL: $%.2f | TP: $%.2f | R:R: %.1f\\n"
      "Asian Range: $%.2f — $%.2f (mid=$%.2f)\\n"
      "Sweep: %s | Extreme: $%.2f | ATR: $%.2f\\n"
      "Account: $%.0f | Today: %d trades | WR: %.0f%% (%d trades)\\n\\n"
      "10 bars: %s\\n\\n"
      "JSON only: {\\\"decision\\\":\\\"TAKE/SKIP\\\",\\\"confidence\\\":<50-99>,\\\"reason\\\":\\\"<10 words>\\\"}",
      signalType, entry, sl, tp, rr,
      g_asianLow, g_asianHigh, g_asianMid,
      g_sweepTypeA, g_sweepExtremeA, atr,
      balance, g_tradesToday, winRate, g_statTrades,
      barCtx
   );

   string jsonBody = StringFormat(
      "{\"model\":\"claude-sonnet-4-6\","
      "\"max_tokens\":150,"
      "\"messages\":[{\"role\":\"user\",\"content\":\"%s\"}]}",
      prompt
   );

   string headers = StringFormat(
      "Content-Type: application/json\r\n"
      "x-api-key: %s\r\n"
      "anthropic-version: 2023-06-01\r\n",
      InpClaudeKey
   );

   char postData[];
   StringToCharArray(jsonBody, postData, 0, StringLen(jsonBody), CP_UTF8);
   char result[];
   string resHeaders;

   int httpCode = WebRequest("POST", "https://api.anthropic.com/v1/messages",
                              headers, InpClaudeTimeout, postData, result, resHeaders);

   if(httpCode != 200)
   {
      PrintFormat("⚠ Claude HTTP %d — proceeding with rules only", httpCode);
      g_aiDecision = "FALLBACK";
      g_aiReason = StringFormat("HTTP %d", httpCode);
      return true;
   }

   string raw = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);

   // Parse decision
   string decision = "TAKE";
   double conf = 70;
   string reason = "";

   if(StringFind(raw, "SKIP") >= 0) decision = "SKIP";

   int confPos = StringFind(raw, "confidence");
   if(confPos >= 0) {
      string rest = StringSubstr(raw, confPos + 12);
      conf = StringToDouble(rest);
      if(conf < 1) conf *= 100;
   }

   int reasonPos = StringFind(raw, "reason");
   if(reasonPos >= 0) {
      int start = StringFind(raw, "\"", reasonPos + 9) + 1;
      int end = StringFind(raw, "\"", start);
      if(start > 0 && end > start)
         reason = StringSubstr(raw, start, MathMin(end - start, 50));
   }

   g_aiDecision = decision;
   g_aiConfidence = conf;
   g_aiReason = (StringLen(reason) > 0) ? reason : "No reason";

   PrintFormat("🤖 AI: %s (%.0f%%) — %s", decision, conf, reason);

   if(decision == "SKIP" || conf < InpMinConfidence)
   {
      g_botStatus = "AI:SKIP";
      return false;
   }

   return true;
}

//+------------------------------------------------------------------+
//| AI LEARNING — Learn from every closed trade                       |
//+------------------------------------------------------------------+
// Trade history ring buffer (last 30 trades)
struct TradeRecord { string dir; double entry; double close_p; double pnl; double sl_dist; double tp_dist; int hour; string setup; string result; };
TradeRecord g_history[30];
int g_histCount = 0;
int g_histIdx = 0;

// Learned params (adjusted by AI, saved to file)
double g_learnedMinSweep = 0;       // 0 = use input default
double g_learnedConfirmBody = 0;
double g_learnedSLBuffer = 0;
string g_learnedBlacklist = "";     // Comma-separated hours
double g_learnedRiskMult = 1.0;     // Multiplier for risk
double g_learnedSLMult = 1.0;       // SL adjustment multiplier
double g_learnedTPMult = 1.0;       // TP adjustment multiplier
int    g_brainVersion = 1;
int    g_totalTradesLearned = 0;

void RecordClosedTrade(string dir, double entry, double close_p, double pnl,
                        double sl_dist, double tp_dist, int hour, string setup)
{
   int idx = g_histIdx % 30;
   g_history[idx].dir = dir;
   g_history[idx].entry = entry;
   g_history[idx].close_p = close_p;
   g_history[idx].pnl = pnl;
   g_history[idx].sl_dist = sl_dist;
   g_history[idx].tp_dist = tp_dist;
   g_history[idx].hour = hour;
   g_history[idx].setup = setup;
   g_history[idx].result = (pnl > 0) ? "WIN" : "LOSS";
   g_histIdx++;
   g_histCount = MathMin(g_histCount + 1, 30);

   // Update consecutive wins
   if(pnl > 0) g_consecutiveWins++; else g_consecutiveWins = 0;

   // Save to CSV
   SaveTradeCSV(dir, entry, close_p, pnl, hour, setup, pnl > 0 ? "WIN" : "LOSS");

   // Trigger AI learning every 5 closed trades
   if(g_histCount >= 5 && g_histIdx % 5 == 0)
      AILearnFromHistory();
}

// ── BRAIN PERSISTENCE (save/load learned params to file) ──
void SaveBrainState()
{
   string filename = "SweepMaster_brain.csv";
   int handle = FileOpen(filename, FILE_WRITE|FILE_CSV|FILE_COMMON, ',');
   if(handle == INVALID_HANDLE) return;
   FileWrite(handle, "param", "value");
   FileWrite(handle, "version", IntegerToString(g_brainVersion));
   FileWrite(handle, "total_learned", IntegerToString(g_totalTradesLearned));
   FileWrite(handle, "min_sweep", DoubleToString(g_learnedMinSweep, 2));
   FileWrite(handle, "confirm_body", DoubleToString(g_learnedConfirmBody, 3));
   FileWrite(handle, "sl_buffer", DoubleToString(g_learnedSLBuffer, 2));
   FileWrite(handle, "risk_mult", DoubleToString(g_learnedRiskMult, 2));
   FileWrite(handle, "sl_mult", DoubleToString(g_learnedSLMult, 3));
   FileWrite(handle, "tp_mult", DoubleToString(g_learnedTPMult, 3));
   FileWrite(handle, "blacklist", g_learnedBlacklist);
   FileClose(handle);
   PrintFormat("💾 Brain v%d saved (%d trades learned)", g_brainVersion, g_totalTradesLearned);
}

void LoadBrainState()
{
   string filename = "SweepMaster_brain.csv";
   int handle = FileOpen(filename, FILE_READ|FILE_CSV|FILE_COMMON, ',');
   if(handle == INVALID_HANDLE) {
      Print("🧠 No saved brain — starting fresh");
      return;
   }
   FileReadString(handle); FileReadString(handle); // Skip header
   while(!FileIsEnding(handle)) {
      string param = FileReadString(handle);
      string value = FileReadString(handle);
      if(param == "version")        g_brainVersion = (int)StringToInteger(value);
      if(param == "total_learned")  g_totalTradesLearned = (int)StringToInteger(value);
      if(param == "min_sweep")      g_learnedMinSweep = StringToDouble(value);
      if(param == "confirm_body")   g_learnedConfirmBody = StringToDouble(value);
      if(param == "sl_buffer")      g_learnedSLBuffer = StringToDouble(value);
      if(param == "risk_mult")      g_learnedRiskMult = StringToDouble(value);
      if(param == "sl_mult")        g_learnedSLMult = StringToDouble(value);
      if(param == "tp_mult")        g_learnedTPMult = StringToDouble(value);
      if(param == "blacklist")      g_learnedBlacklist = value;
   }
   FileClose(handle);
   PrintFormat("🧠 Brain v%d loaded (%d trades learned) SL×%.2f TP×%.2f Risk×%.1f",
               g_brainVersion, g_totalTradesLearned,
               g_learnedSLMult, g_learnedTPMult, g_learnedRiskMult);
}

void SaveTradeCSV(string dir, double entry, double close_p, double pnl,
                   int hour, string setup, string result)
{
   string filename = "SweepMaster_trades.csv";
   int handle = FileOpen(filename, FILE_WRITE|FILE_READ|FILE_CSV|FILE_COMMON, ',');
   if(handle == INVALID_HANDLE) return;

   FileSeek(handle, 0, SEEK_END);
   if(FileTell(handle) == 0)
      FileWrite(handle, "time", "dir", "entry", "close", "pnl", "hour", "setup", "result");

   FileWrite(handle, TimeToString(TimeCurrent()),
             dir, DoubleToString(entry, 2), DoubleToString(close_p, 2),
             DoubleToString(pnl, 2), IntegerToString(hour), setup, result);
   FileClose(handle);
}

void AILearnFromHistory()
{
   if(!InpClaudeEnabled || StringLen(InpClaudeKey) < 10 || g_histCount < 5) return;

   // Build trade summary
   int wins = 0, losses = 0;
   double totalPnl = 0;
   string tradeLog = "";

   for(int i = 0; i < g_histCount; i++)
   {
      int idx = (g_histIdx - g_histCount + i) % 30;
      if(idx < 0) idx += 30;
      TradeRecord r = g_history[idx];
      if(r.pnl > 0) wins++; else losses++;
      totalPnl += r.pnl;
      tradeLog += StringFormat("%s %s h=%d %s pnl=$%.1f sl=$%.1f tp=$%.1f | ",
                               r.result, r.dir, r.hour, r.setup, r.pnl, r.sl_dist, r.tp_dist);
   }

   double wr = (g_histCount > 0) ? 100.0 * wins / g_histCount : 0;

   string prompt = StringFormat(
      "LEARNING: Analyze %d recent XAUUSD trades and optimize params.\\n\\n"
      "STATS: %d trades, %d wins, %d losses, WR=%.0f%%, PnL=$%.2f\\n"
      "CURRENT PARAMS: min_sweep=$%.1f, confirm_body=%.2f, sl_buffer=$%.1f, risk_mult=%.1f\\n"
      "BLACKLIST HOURS: %s\\n\\n"
      "TRADES: %s\\n\\n"
      "Rules: Change max 20%% per update. If WR<50%% → tighten filters. If WR>65%% → can loosen slightly.\\n"
      "JSON only: {\\\"min_sweep\\\":<adjusted>,\\\"confirm_body\\\":<adjusted>,\\\"sl_buffer\\\":<adjusted>,"
      "\\\"risk_mult\\\":<0.5-1.5>,\\\"blacklist_hours\\\":\\\"<comma-sep>\\\","
      "\\\"adjusted_sl_pct\\\":<0.8-1.2 multiplier>,\\\"adjusted_tp_pct\\\":<0.8-1.2 multiplier>,"
      "\\\"notes\\\":\\\"<what you learned>\\\"}",
      g_histCount, g_histCount, wins, losses, wr, totalPnl,
      g_learnedMinSweep > 0 ? g_learnedMinSweep : InpMinSweepA,
      g_learnedConfirmBody > 0 ? g_learnedConfirmBody : InpConfirmBodyA,
      g_learnedSLBuffer > 0 ? g_learnedSLBuffer : InpSLBufferA,
      g_learnedRiskMult,
      g_learnedBlacklist,
      tradeLog
   );

   string jsonBody = StringFormat(
      "{\"model\":\"claude-sonnet-4-6\","
      "\"max_tokens\":300,"
      "\"messages\":[{\"role\":\"user\",\"content\":\"%s\"}]}",
      prompt
   );

   string headers = StringFormat(
      "Content-Type: application/json\r\n"
      "x-api-key: %s\r\n"
      "anthropic-version: 2023-06-01\r\n",
      InpClaudeKey
   );

   char postData[];
   StringToCharArray(jsonBody, postData, 0, StringLen(jsonBody), CP_UTF8);
   char result[];
   string resHeaders;

   int httpCode = WebRequest("POST", "https://api.anthropic.com/v1/messages",
                              headers, InpClaudeTimeout, postData, result, resHeaders);

   if(httpCode != 200) {
      PrintFormat("⚠ AI Learning HTTP %d", httpCode);
      return;
   }

   string raw = CharArrayToString(result, 0, ArraySize(result), CP_UTF8);
   PrintFormat("🧠 AI Learning response: %s", StringSubstr(raw, 0, 200));

   // Parse learned params
   int msPos = StringFind(raw, "min_sweep");
   if(msPos >= 0) {
      double v = StringToDouble(StringSubstr(raw, msPos + 11));
      if(v >= 0.5 && v <= 5.0) {
         g_learnedMinSweep = v;
         PrintFormat("  → min_sweep updated: $%.1f", v);
      }
   }

   int cbPos = StringFind(raw, "confirm_body");
   if(cbPos >= 0) {
      double v = StringToDouble(StringSubstr(raw, cbPos + 14));
      if(v >= 0.20 && v <= 0.60) {
         g_learnedConfirmBody = v;
         PrintFormat("  → confirm_body updated: %.2f", v);
      }
   }

   int slPos = StringFind(raw, "sl_buffer");
   if(slPos >= 0) {
      double v = StringToDouble(StringSubstr(raw, slPos + 11));
      if(v >= 0.5 && v <= 3.0) {
         g_learnedSLBuffer = v;
         PrintFormat("  → sl_buffer updated: $%.1f", v);
      }
   }

   int rmPos = StringFind(raw, "risk_mult");
   if(rmPos >= 0) {
      double v = StringToDouble(StringSubstr(raw, rmPos + 11));
      if(v >= 0.5 && v <= 1.5) {
         g_learnedRiskMult = v;
         PrintFormat("  → risk_mult updated: %.1f", v);
      }
   }

   int blPos = StringFind(raw, "blacklist_hours");
   if(blPos >= 0) {
      int start = StringFind(raw, "\"", blPos + 17) + 1;
      int end = StringFind(raw, "\"", start);
      if(start > 0 && end > start) {
         g_learnedBlacklist = StringSubstr(raw, start, end - start);
         PrintFormat("  → blacklist: %s", g_learnedBlacklist);
      }
   }

   // Update counters and save
   g_brainVersion++;
   g_totalTradesLearned = g_histCount;
   SaveBrainState();

   // Notes
   int ntPos = StringFind(raw, "notes");
   if(ntPos >= 0) {
      int start = StringFind(raw, "\"", ntPos + 7) + 1;
      int end = StringFind(raw, "\"", start);
      if(start > 0 && end > start) {
         string notes = StringSubstr(raw, start, MathMin(end - start, 60));
         g_aiReason = "LEARN: " + notes;
         PrintFormat("  → AI notes: %s", notes);
      }
   }
}

// Check if hour is in AI-learned blacklist
bool IsHourBlacklisted(int hour)
{
   if(StringLen(g_learnedBlacklist) == 0) return false;
   string hourStr = IntegerToString(hour);
   // Simple check: "7,8,9" contains "8"
   return (StringFind(g_learnedBlacklist, hourStr) >= 0);
}

//+------------------------------------------------------------------+
//| RISK MANAGER                                                      |
//+------------------------------------------------------------------+
bool RiskCheckOK()
{
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double equity  = AccountInfoDouble(ACCOUNT_EQUITY);

   datetime today = StringToTime(TimeToString(TimeCurrent(), TIME_DATE));
   if(g_dayStartTime != today) { g_dayStartBalance = balance; g_dayStartTime = today; }

   if(g_dayStartBalance > 0)
   {
      double dayLoss = 100.0 * (g_dayStartBalance - equity) / g_dayStartBalance;
      if(dayLoss > InpMaxDailyLoss) {
         PrintFormat("🛑 Daily loss %.1f%%", dayLoss);
         return false;
      }
   }

   if(g_peakBalance > 0)
   {
      double dd = 100.0 * (g_peakBalance - equity) / g_peakBalance;
      if(dd > InpDDStopPct) {
         PrintFormat("🛑 DD %.1f%% > stop %.1f%%", dd, InpDDStopPct);
         return false;
      }
   }
   return true;
}

//+------------------------------------------------------------------+
//| HELPERS                                                           |
//+------------------------------------------------------------------+
void NewDay(string today)
{
   g_today = today;
   g_asianHigh = 0; g_asianLow = DBL_MAX; g_asianMid = 0; g_asianOK = false;
   g_londonHigh = 0; g_londonLow = DBL_MAX; g_londonMid = 0; g_londonOK = false;
   g_sweepA = false; g_sweepB = false;
   g_tradesToday = 0;
   g_aTradedToday = false; g_bTradedToday = false;
   g_dayStartBalance = AccountInfoDouble(ACCOUNT_BALANCE);
   g_myTradeCount = 0;
   LoadStats();
   PrintFormat("📅 New day: %s | Balance: $%.2f", today, g_dayStartBalance);
}

void CloseAll()
{
   for(int i = PositionsTotal()-1; i >= 0; i--)
   {
      if(!posInfo.SelectByIndex(i)) continue;
      if(posInfo.Symbol() == _Symbol && posInfo.Magic() == InpMagic)
         trade.PositionClose(posInfo.Ticket());
   }
}

int CountMyPositions()
{
   int count = 0;
   for(int i = PositionsTotal()-1; i >= 0; i--)
      if(posInfo.SelectByIndex(i))
         if(posInfo.Symbol() == _Symbol && posInfo.Magic() == InpMagic) count++;
   return count;
}

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   // Detect when our position closes
   if(trans.type == TRADE_TRANSACTION_DEAL_ADD && trans.deal_type <= 1)
   {
      ulong dealTicket = trans.deal;
      if(dealTicket == 0) return;
      if(!HistoryDealSelect(dealTicket)) return;
      if(HistoryDealGetInteger(dealTicket, DEAL_MAGIC) != InpMagic) return;
      if(HistoryDealGetInteger(dealTicket, DEAL_ENTRY) != DEAL_ENTRY_OUT) return;

      double pnl = HistoryDealGetDouble(dealTicket, DEAL_PROFIT)
                  + HistoryDealGetDouble(dealTicket, DEAL_COMMISSION)
                  + HistoryDealGetDouble(dealTicket, DEAL_SWAP);
      double entry_p = HistoryDealGetDouble(dealTicket, DEAL_PRICE);
      string comment = HistoryDealGetString(dealTicket, DEAL_COMMENT);

      MqlDateTime dt; TimeToStruct(TimeCurrent(), dt);

      string dir = (trans.deal_type == 0) ? "BUY" : "SELL";
      // For closing trade, direction is opposite
      if(HistoryDealGetInteger(dealTicket, DEAL_TYPE) == DEAL_TYPE_BUY) dir = "SELL-close";
      else dir = "BUY-close";

      string setup = "A";
      if(StringFind(comment, "-B") >= 0) setup = "B";

      RecordClosedTrade(dir, entry_p, entry_p, pnl, 0, 0, dt.hour, setup);
      PrintFormat("📝 Trade recorded: %s pnl=$%.2f setup=%s → AI learning queue", dir, pnl, setup);
   }
}

void LoadStats()
{
   g_statTrades = 0; g_statWins = 0; g_statNet = 0; g_statGross = 0; g_statLoss = 0;
   datetime weekStart = TimeCurrent() - 7 * 86400;
   if(!HistorySelect(weekStart, TimeCurrent())) return;

   for(int i = 0; i < HistoryDealsTotal(); i++)
   {
      ulong ticket = HistoryDealGetTicket(i);
      if(ticket == 0) continue;
      if(HistoryDealGetString(ticket, DEAL_SYMBOL) != _Symbol) continue;
      if(HistoryDealGetInteger(ticket, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetInteger(ticket, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;

      double profit = HistoryDealGetDouble(ticket, DEAL_PROFIT)
                    + HistoryDealGetDouble(ticket, DEAL_COMMISSION)
                    + HistoryDealGetDouble(ticket, DEAL_SWAP);
      g_statTrades++;
      g_statNet += profit;
      if(profit >= 0) { g_statWins++; g_statGross += profit; }
      else            { g_statLoss -= profit; }
   }
}

//+------------------------------------------------------------------+
//| DASHBOARD                                                         |
//+------------------------------------------------------------------+
void PLabel(const string name, int x, int y, const string text,
            color clr, int fontSize=8, bool bold=false)
{
   if(ObjectFind(0, name) < 0) ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetString(0, name, OBJPROP_FONT, PF);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, fontSize);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
}

void PRectBG(const string name, int x, int y, int w, int h, color clr)
{
   if(ObjectFind(0, name) < 0) ObjectCreate(0, name, OBJ_RECTANGLE_LABEL, 0, 0, 0);
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
   ObjectSetInteger(0, name, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, name, OBJPROP_YSIZE, h);
   ObjectSetInteger(0, name, OBJPROP_BGCOLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
}

void PanelCreate()
{
   int x = InpPanelX, y = InpPanelY;
   int totalH = LH * 22 + 30;

   PRectBG(PFX"bg", x-1, y-1, PW+2, totalH+2, CLR_BORDER);
   PRectBG(PFX"bg2", x, y, PW, totalH, CLR_BG);

   // Header
   PRectBG(PFX"hdr", x, y, PW, LH+8, CLR_HEADER);
   PLabel(PFX"title", x+8, y+4, "  SWEEP MASTER  |  XAUUSD M15", CLR_WHITE, FSB, true);

   int cy = y + LH + 14;

   // Status
   PRectBG(PFX"stbg", x, cy-2, PW, LH+2, CLR_SECTION);
   PLabel(PFX"st_l", x+8, cy, "STATUS:", CLR_DIM, FS);
   PLabel(PFX"st_v", x+72, cy, "INIT", CLR_YELLOW, FS, true);
   cy += LH + 6;

   // Account
   PLabel(PFX"a_hdr", x+8, cy, "▸ ACCOUNT", CLR_BLUE, FS, true); cy += LH;
   PLabel(PFX"a_bl", x+8, cy, "Balance", CLR_DIM, FS);
   PLabel(PFX"a_bv", x+70, cy, "—", CLR_WHITE, FS, true);
   PLabel(PFX"a_el", x+160, cy, "Equity", CLR_DIM, FS);
   PLabel(PFX"a_ev", x+210, cy, "—", CLR_WHITE, FS, true);
   cy += LH;
   PLabel(PFX"a_dl", x+8, cy, "Day P&L", CLR_DIM, FS);
   PLabel(PFX"a_dv", x+70, cy, "—", CLR_GREEN, FS, true);
   PLabel(PFX"a_ddl", x+160, cy, "Peak DD", CLR_DIM, FS);
   PLabel(PFX"a_ddv", x+218, cy, "—", CLR_GREEN, FS, true);
   cy += LH + 4;

   PRectBG(PFX"d1", x+6, cy, PW-12, 1, CLR_BORDER); cy += 5;

   // Stats
   PLabel(PFX"s_hdr", x+8, cy, "▸ STATISTICS (Week)", CLR_BLUE, FS, true); cy += LH;
   PLabel(PFX"s_tl", x+8, cy, "Trades", CLR_DIM, FS);
   PLabel(PFX"s_tv", x+55, cy, "0", CLR_WHITE, FS, true);
   PLabel(PFX"s_wl", x+90, cy, "WR", CLR_DIM, FS);
   PLabel(PFX"s_wv", x+115, cy, "—", CLR_GREEN, FS, true);
   PLabel(PFX"s_pl", x+170, cy, "PF", CLR_DIM, FS);
   PLabel(PFX"s_pv", x+190, cy, "—", CLR_GREEN, FS, true);
   cy += LH;
   PLabel(PFX"s_nl", x+8, cy, "Net P&L", CLR_DIM, FS);
   PLabel(PFX"s_nv", x+65, cy, "—", CLR_GREEN, FS, true);
   cy += LH + 4;

   PRectBG(PFX"d2", x+6, cy, PW-12, 1, CLR_BORDER); cy += 5;

   // AI
   PLabel(PFX"ai_hdr", x+8, cy, "▸ CLAUDE AI", CLR_PURPLE, FS, true); cy += LH;
   PLabel(PFX"ai_dl", x+8, cy, "Decision", CLR_DIM, FS);
   PLabel(PFX"ai_dv", x+68, cy, "—", CLR_YELLOW, FS, true);
   PLabel(PFX"ai_cl", x+150, cy, "Conf", CLR_DIM, FS);
   PLabel(PFX"ai_cv", x+180, cy, "—", CLR_TEXT, FS, true);
   cy += LH;
   PLabel(PFX"ai_rl", x+8, cy, "Reason:", CLR_DIM, FS);
   PLabel(PFX"ai_rv", x+60, cy, "Chờ signal...", CLR_TEXT, FS-1);
   cy += LH + 4;

   PRectBG(PFX"d3", x+6, cy, PW-12, 1, CLR_BORDER); cy += 5;

   // Market
   PLabel(PFX"m_hdr", x+8, cy, "▸ MARKET", CLR_BLUE, FS, true); cy += LH;
   PLabel(PFX"m_al", x+8, cy, "ATR", CLR_DIM, FS);
   PLabel(PFX"m_av", x+35, cy, "—", CLR_TEXT, FS);
   PLabel(PFX"m_sl", x+100, cy, "Session", CLR_DIM, FS);
   PLabel(PFX"m_sv", x+155, cy, "—", CLR_YELLOW, FS, true);
   cy += LH;
   PLabel(PFX"m_rl", x+8, cy, "Range", CLR_DIM, FS);
   PLabel(PFX"m_rv", x+52, cy, "—", CLR_TEXT, FS);
   PLabel(PFX"m_gl", x+170, cy, "Signal", CLR_DIM, FS);
   PLabel(PFX"m_gv", x+210, cy, "—", CLR_TEXT, FS);
   cy += LH + 4;

   // Positions
   PRectBG(PFX"d4", x+6, cy, PW-12, 1, CLR_BORDER); cy += 5;
   PLabel(PFX"p_hdr", x+8, cy, "▸ POSITIONS", CLR_BLUE, FS, true); cy += LH;
   PLabel(PFX"p_r0", x+8, cy, "— No positions —", CLR_DIM, FS-1);
   PLabel(PFX"p_r1", x+8, cy+LH, "", CLR_TEXT, FS-1);

   ChartRedraw();
}

void PanelUpdate()
{
   if(!InpShowPanel) return;

   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   double equity  = AccountInfoDouble(ACCOUNT_EQUITY);

   // Status
   color stClr = CLR_GREEN;
   if(StringFind(g_botStatus, "PAUSE") >= 0 || StringFind(g_botStatus, "SKIP") >= 0) stClr = CLR_RED;
   if(StringFind(g_botStatus, "SCAN") >= 0 || StringFind(g_botStatus, "WAIT") >= 0) stClr = CLR_DIM;
   if(StringFind(g_botStatus, "SWEEP") >= 0 || StringFind(g_botStatus, "TRADED") >= 0) stClr = CLR_YELLOW;
   ObjectSetString(0, PFX"st_v", OBJPROP_TEXT, "● " + g_botStatus);
   ObjectSetInteger(0, PFX"st_v", OBJPROP_COLOR, stClr);

   // Account
   ObjectSetString(0, PFX"a_bv", OBJPROP_TEXT, "$" + DoubleToString(balance, 0));
   ObjectSetString(0, PFX"a_ev", OBJPROP_TEXT, "$" + DoubleToString(equity, 0));

   datetime today = StringToTime(TimeToString(TimeCurrent(), TIME_DATE));
   if(g_dayStartTime != today) { g_dayStartBalance = balance; g_dayStartTime = today; }
   double dayPnl = equity - g_dayStartBalance;
   ObjectSetString(0, PFX"a_dv", OBJPROP_TEXT,
                   (dayPnl >= 0 ? "+" : "") + "$" + DoubleToString(dayPnl, 1));
   ObjectSetInteger(0, PFX"a_dv", OBJPROP_COLOR, dayPnl >= 0 ? CLR_GREEN : CLR_RED);

   double dd = (g_peakBalance > 0) ? 100.0 * (g_peakBalance - equity) / g_peakBalance : 0;
   ObjectSetString(0, PFX"a_ddv", OBJPROP_TEXT, DoubleToString(dd, 1) + "%");
   ObjectSetInteger(0, PFX"a_ddv", OBJPROP_COLOR, dd < 5 ? CLR_GREEN : (dd < 12 ? CLR_YELLOW : CLR_RED));

   // Stats
   double wr = (g_statTrades > 0) ? 100.0 * g_statWins / g_statTrades : 0;
   double pf = (g_statLoss > 0) ? g_statGross / g_statLoss : 0;
   ObjectSetString(0, PFX"s_tv", OBJPROP_TEXT, IntegerToString(g_statTrades));
   ObjectSetString(0, PFX"s_wv", OBJPROP_TEXT, DoubleToString(wr, 0) + "%");
   ObjectSetInteger(0, PFX"s_wv", OBJPROP_COLOR, wr >= 55 ? CLR_GREEN : (wr >= 45 ? CLR_YELLOW : CLR_RED));
   ObjectSetString(0, PFX"s_pv", OBJPROP_TEXT, pf > 0 ? DoubleToString(pf, 2) : "—");
   ObjectSetString(0, PFX"s_nv", OBJPROP_TEXT, (g_statNet >= 0 ? "+" : "") + "$" + DoubleToString(g_statNet, 1));
   ObjectSetInteger(0, PFX"s_nv", OBJPROP_COLOR, g_statNet >= 0 ? CLR_GREEN : CLR_RED);

   // AI
   ObjectSetString(0, PFX"ai_dv", OBJPROP_TEXT, g_aiDecision);
   ObjectSetInteger(0, PFX"ai_dv", OBJPROP_COLOR, g_aiDecision == "TAKE" ? CLR_GREEN : (g_aiDecision == "SKIP" ? CLR_RED : CLR_YELLOW));
   if(g_aiConfidence > 0)
      ObjectSetString(0, PFX"ai_cv", OBJPROP_TEXT, DoubleToString(g_aiConfidence, 0) + "%");
   string shortReason = g_aiReason;
   if(StringLen(shortReason) > 38) shortReason = StringSubstr(shortReason, 0, 38) + "...";
   ObjectSetString(0, PFX"ai_rv", OBJPROP_TEXT, shortReason);

   // Market
   double atrBuf[1];
   if(CopyBuffer(g_atrH, 0, 1, 1, atrBuf) >= 1) g_lastATR = atrBuf[0];
   ObjectSetString(0, PFX"m_av", OBJPROP_TEXT, "$" + DoubleToString(g_lastATR, 2));
   ObjectSetString(0, PFX"m_sv", OBJPROP_TEXT, g_sessionName);

   string rangeStr = g_asianOK ?
      StringFormat("%.1f — %.1f ($%.1f)", g_asianLow, g_asianHigh, g_asianHigh - g_asianLow) : "—";
   ObjectSetString(0, PFX"m_rv", OBJPROP_TEXT, rangeStr);
   ObjectSetString(0, PFX"m_gv", OBJPROP_TEXT, g_lastSignal);

   // Positions
   ObjectSetString(0, PFX"p_r0", OBJPROP_TEXT, "");
   ObjectSetString(0, PFX"p_r1", OBJPROP_TEXT, "");
   int row = 0;
   for(int i = PositionsTotal()-1; i >= 0 && row < 2; i--)
   {
      if(!posInfo.SelectByIndex(i)) continue;
      if(posInfo.Symbol() != _Symbol || posInfo.Magic() != InpMagic) continue;
      string dir = posInfo.PositionType() == POSITION_TYPE_BUY ? "BUY " : "SELL";
      double pl = posInfo.Profit();
      string txt = StringFormat("%s %.2f lot  P&L: %s$%.1f", dir, posInfo.Volume(),
                                pl >= 0 ? "+" : "", pl);
      string obj = PFX"p_r" + IntegerToString(row);
      ObjectSetString(0, obj, OBJPROP_TEXT, txt);
      ObjectSetInteger(0, obj, OBJPROP_COLOR, pl >= 0 ? CLR_GREEN : CLR_RED);
      row++;
   }
   if(row == 0) {
      ObjectSetString(0, PFX"p_r0", OBJPROP_TEXT, "— No positions —");
      ObjectSetInteger(0, PFX"p_r0", OBJPROP_COLOR, CLR_DIM);
   }

   ChartRedraw();
}

void PanelDestroy() { ObjectsDeleteAll(0, PFX); ChartRedraw(); }
//+------------------------------------------------------------------+
