# Phase 4 status: counterfactual growth and deficit attribution

| Item | Status |
|---|---|
| Engine, baselines, intervals, abstention, database, API, scripts | **Implemented and tested** |
| Placebo target (at most 10% false attribution) | **Not demonstrated**: measured 6.9%, 95% interval 3.7-10.5% |
| Answers for the test squares | **"Cannot tell" in all 18 cases** (3 squares, 6 events) |
| Validation on genuine delta fields or real damage | **Blocked**: no field boundaries, crop labels or damage records |
| Crop simulation (PCSE/WOFOST) | **Blocked**: no validated local paddy parameters |
| Phase 5, certificates | Not started |

A deficit here is a difference in a canopy greenness indicator. It is not physical damage, yield loss or compensation.

## Data

- **Comparison pool:** 240 experimental 150 m cropland squares in 8 delta zones, drawn at random, with genuine satellite and
  weather series for 8 samba seasons (2018-19 to 2025-26). They are not genuine fields and not confirmed paddy.
- **Surveyed paddy abroad:** the Phase 3 surveys from Sri Lanka, Madagascar and Java, as a second check.
- **Tuning and testing share neither a zone nor a season.** Tuning: 4 western zones, 2020-21 to 2022-23. Testing: 4 eastern
  zones, 2023-24 to 2025-26. Tests use artificial events on squares with no water signal and no heavy rain.

## Which method predicts best

Mean absolute error of the indicator (0-1) over the 36 days after an artificial event, on the 233 test cases every method
could answer:

| Method | Test error | False attribution (95% interval) |
|---|---|---|
| **Matched fields** (selected on tuning data) | **0.102** | 6.9% (3.7-10.5) |
| Ensemble of matched fields and earlier seasons | 0.102 | 4.9% (2.5-7.5) |
| Plain synthetic control | 0.106 | 10.4% (6.3-14.4) |
| Historical seasons, matched by crop age | 0.115 | 6.2% (3.1-9.6) |
| Seasonal average | 0.132 | 5.7% (2.7-9.5) |
| Difference-in-differences | 0.183 | 6.0% (1.9-10.2) |
| Before and after | 0.227 | 1.2% (0.3-2.2) |

The top three are close. The ensemble was worse on the tuning data (0.108 against 0.098), so the simpler method was kept. It
would have met the target on the test data, but choosing it for that reason would make the test meaningless; it needs a
new, untouched test. A low false rate can also just mean wide intervals, as for before-and-after.

## Placebo, intervals and synthetic experiments (selected method)

| Check | Result |
|---|---|
| Coverage of the 90% intervals, other zones and later seasons | 92% for the mean, 95% for the curve |
| False attribution on 405 surveyed paddy cases abroad | 4.2% (2.1-7.1); interval coverage 92% |
| Weakest zone | Thiruthuraipoondi, 16% of 62 cases |
| Undisturbed cases in mid-November | **none**: monsoon rain disturbed every one, so that time of season is untested |
| Beyond 36 days after an event | no interval: too few calibration groups |

**Synthetic, not damage validation:** a known deficit was subtracted from 277 genuine undisturbed curves.

| Injected deficit | MAE | RMSE | Detected |
|---|---|---|---|
| 0.05 | 0.105 | 0.138 | 13% |
| 0.10 | 0.105 | 0.138 | 17% |
| 0.20 | 0.105 | 0.138 | 31% |
| 0.30 | 0.104 | 0.138 | 50% |

The error hardly changes because the injection is simply added to the prediction error. **Half of the large deficits are missed.**

**Synthetic, stress before the event:** with the whole curve lowered by 0.1, false attribution rose to **14.6%** (9.9-19.0).
The engine expects part of an earlier gap to close, so some old stress is still blamed on the event.

## How it works

- **Indicator:** NDVI and EVI on fixed scales. Where optical data is missing, radar fills in with a much larger stated error
  (0.26 against 0.05), because it follows the canopy only weakly. Periods without observations stay empty. 12-day periods
  are counted from the event, so none mixes before and after.
- **Matched fields:** controls must look like paddy, have a radar baseline, no water signal and no heavy rain, and be similar in
  planting period, terrain, rain and pre-event curve (restricted time warping). Variety and irrigation are compared only
  where recorded; for these squares they are not.
- **Expected curve:** starts from the real condition just before the event. Without controls, the next best method draws an
  experimental curve and the answer stays "Cannot tell".
- **Attribution:** splits the deficit into pre-existing, attributed and unexplained. The attributed part cannot exceed the share
  of pixels with a water signal. Stage, duration and depth are stored, but adjust no number: no calibrated relation exists.
- **"Cannot tell"** follows from an unidentified crop, too few controls or observations, unclear exposure, wide intervals, an
  unpredictable field, an untested time of season, or a failed placebo test. It always recommends an inspection. While
  the placebo target is not demonstrated, the engine gives no other answer.

## Commands (PowerShell, from the project folder)

```powershell
.venv\Scripts\python scripts\counterfactual.py panel
.venv\Scripts\python scripts\counterfactual.py build
.venv\Scripts\python scripts\counterfactual.py run --area TEST-CTB-01 --event NGP-2025-11
.venv\Scripts\python scripts\counterfactual.py experiments
.venv\Scripts\python scripts\counterfactual.py simulation
.venv\Scripts\python scripts\counterfactual.py status
```

`panel` takes about 15 minutes and `build` about 10 the first time. Run `scripts\intelligence.py exposure` for an area before
`run`. Settings are in `configs/counterfactual.json`; changing them requires a new `build`. API: `/areas/{code}/counterfactuals`,
`/counterfactuals/{id}`, `/experiments`. Engines and series are in `data/processed/counterfactual` (not in Git).

## Needed to go further

1. Genuine field boundaries with consent, transplanting dates, variety and irrigation.
2. Verified records of flooded and unflooded fields with observed crop condition, to test real attribution.
3. Calibrated and locally validated paddy parameters, for the crop simulation.
