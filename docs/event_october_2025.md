# Historical case: October 2025 paddy inundation (`NGP-2025-10`)

**Status: provisional.** Stored search window: 12 to 31 October 2025. It bounds the search; it is not a flood duration.

## What sources say

| Date | Source | Nagapattinam content | Names a pilot village? |
|---|---|---|---|
| 21 Oct 2025 | [The Hindu, read as a repost][h] | Rain on 20-21 Oct, district average 5.6 cm to 6 a.m. on 21 Oct (Velankanni 8.4, Thirukkuvalai 3.4). Harvest-ready kuruvai and newly transplanted samba "suffered water stagnation". No area given | No |
| 22 Oct 2025 | [News Today][n] | Ten days of downpour; young samba inundated in delta districts | No |
| 21 Oct 2025 | [DT Next][d1] | 50,000 acres of paddy damaged in the district, attributed only to "sources" | No |
| 12 Nov 2025 | [DT Next][d2] | Agriculture Department: about 14,000 acres across three districts, after rain "over the past week" | No |
| 26 Nov 2025 | [IANS via Mangalorean][m] | Over 500 acres of samba lost in Karuvelankadai, Chetticheri and Melachetticheri together | **Karuvelankadai, but in November** |

## What follows

- The event is supported at **district** level. Village-level impact in October is **unverified for all three pilots**.
- Thirukkuvalai, the station for Thiruvaimur's taluk, had the *lowest* reported rain on 20-21 October. Thiruvaimur may
  have been less affected. That is a hypothesis to test, not a finding.
- Rain and flooding returned in November 2025. Loss seen at harvest cannot be assigned to October alone, so
  November is recorded separately as [`NGP-2025-11`](event_november_2025.md). For Karuvelankadai, November has the stronger
  evidence.
- Transplanted samba stands in water by design, so standing water alone does not show damage.

## Satellite availability

Catalogue listing only; no imagery was processed. Dates are the same for all three villages.

- **Sentinel-1:** 8 and 20 Sep, **14 and 26 Oct**, 7 and 19 Nov, 1, 2 and 13 Dec 2025. All are descending, orbit 92, except 2 Dec
  (ascending, orbit 27). About 211 earlier scenes exist from Oct 2018 for a baseline.
- **Sentinel-2, under 30% scene cloud:** 6 Oct (4%), 11 Oct (29%), **31 Oct (2%)**, 10 Nov (19%), 15 Dec (11%). From 16 to 26 Oct
  every scene was at least 95% cloud.

**Gap:** no radar image between 14 and 26 October, so the 20-21 October peak was not observed. Short flooding that drained
within five days may be invisible. The expected 2 October pass is also missing.

## Needed to verify the event

1. October 2025 inspection or loss enumeration for the three villages (Agriculture and Revenue departments).
2. Daily station rainfall for October and November 2025 (IMD).
3. Dated photographs or officer notes tied to individual survey numbers.
4. The owner's own source for choosing these villages, if there is one, added to `configs/flood_events.json`.

[h]: https://aajkiduniya.com/paddy-fields-inundated-as-moderate-to-heavy-rain-lashes-delta-districts/
[n]: https://newstodaynet.com/2025/10/22/paddy-crops-under-water-in-delta-areas/
[d1]: https://www.dtnext.in/amp/story/news/tamilnadu/kuruvai-samba-in-several-thousand-acres-under-water-as-heavy-rain-batters-delta-850323
[d2]: https://www.dtnext.in/news/tamilnadu/over-14000-acres-of-ready-to-harvest-paddy-in-delta-damaged-confirms-agriculture-department-852787
[m]: https://www.mangalorean.com/4-districts-of-tn-on-high-alert-as-deep-depression-nears-cyclone-intensity/
