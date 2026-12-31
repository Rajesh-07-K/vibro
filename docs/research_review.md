# Research review

**How citations were checked.** Every DOI below was matched to its title and first author in Crossref on 31 Dec 2026,
except where another source is linked. Findings come from abstracts, search summaries or official pages, **not full-text
reading**, so read the papers before quoting numbers in a thesis or publication.

## Findings by topic

**Paddy mapping and phenology.** Paddy is identified by its flooded transplanting stage. Xiao et al. (2005) did this with
MODIS [1]. In the Cauvery Delta, Sellaperumal et al. (2025) used Sentinel-1A backscatter minima at season start and
peaks at heading to map samba rice for 2017-2023, reporting 88.5-94.5% accuracy and 456,601-524,723 ha [2]. Main planting
ran from late September to early November in every year but 2018. *Consequence: transplanting water looks like flood
water, so flood detection must know each field's crop stage.*

**Local datasets.** SICKLE (Sani et al., 2024) provides 2,370 season samples from 388 delta plots with crop type, phenology
and yield labels [3]. No flood damage labels are described.

**SAR flood mapping.** Automated Sentinel-1 open-water mapping is mature [4], with public benchmarks [5]. Detecting water
beneath vegetation is a separate and harder problem [6].

**Flood crop damage.** Rahman and Di (2020) review remote-sensing flood crop loss studies [7]. Examples include near
real-time rice damage from MODIS in Cambodia [8] and a crop flood damage index [9].

**Counterfactuals and synthetic control.** The method comes from Abadie, Diamond and Hainmueller [10], with
interactive-fixed-effects [11] and Bayesian structural time-series [12] variants. Serra-Burriel et al. (2021) applied
it to satellite data for wildfires and reported a pre-event error about five times smaller than simple controls [13].

**Recovery.** Submergence at the vegetative stage affects rice growth and yield [14]. A single post-flood image cannot
separate temporary stress from lasting loss, so repeated observation is needed.

**Uncertainty.** Conformal prediction gives distribution-free intervals and has been used in remote sensing [15]. Its
guarantee assumes exchangeable samples, which spatially clustered fields violate, so blocks must be held out by place.

**Lodging.** Reviews and Sentinel studies concentrate on wheat [16, 17]. For rice, combining Sentinel-1 and Sentinel-2
reached 91.29% accuracy after Typhoon Lingling [18].

## Comparison with existing programmes

| | Purpose | Unit | Evidence | What VIBRO AI would add |
|---|---|---|---|---|
| **PMFBY** | National crop insurance scheme | Insurance unit; individual farm for localised and post-harvest loss | Crop cutting, technology-based yield, loss survey | Flood attribution as supporting evidence, not a replacement |
| **YES-TECH** | Technology-based yield estimate, with at least 30% weight for paddy and wheat from Kharif 2023 ([PIB][p1]) | Insurance unit | Yield models blended with crop cutting | *Why* the yield fell: loss from the flood versus other causes |
| **CLAP** | Mobile crop loss assessment app for localised and post-harvest claims ([PIB][p2]) | Farm or parcel | Field survey | Pre-flood baseline and a dated satellite trajectory |
| **Cropin** | Commercial crop intelligence, including insurance ([vendor][c1]) | Plot | Proprietary satellite analytics; vendor claims, not independently verified | Open method, stated uncertainty, delta-specific validation |

The PIB pages blocked direct access. Their statements come from a search index: open both links in a browser before citing.

## Research gaps

These are gaps in what this review found, not proof that no such work exists.

1. **Attribution.** Studies map flood extent or damage. None found estimates a field's no-flood trajectory for paddy
   losses with satellite-based synthetic control.
2. **Field-level flood labels.** No public delta dataset found has flood depth, duration, damage and recovery per field.
3. **Stage confusion.** Separating transplanting water from flood water needs field-level planting dates.
4. **Recovery and replanting** are rarely separated from permanent loss.
5. **Decision-ready uncertainty.** Accuracy is usually reported per map, not as an interval per field.

**Phase 1 response:** the registry records planting date and stage; the ground-truth form records depth and duration as
ranges, and recovery and replanting as separate classes; comparison fields are part of the survey design.

## References

1. Xiao et al. (2005). *Remote Sensing of Environment*. https://doi.org/10.1016/j.rse.2004.12.009
2. Sellaperumal et al. (2025). *Scientific Reports*. https://doi.org/10.1038/s41598-025-91655-z
3. Sani et al. (2024). SICKLE. *WACV 2024*. https://doi.org/10.1109/WACV57701.2024.00589
4. Twele et al. (2016). *Int. J. Remote Sensing*. https://doi.org/10.1080/01431161.2016.1192304
5. Bonafilia et al. (2020). Sen1Floods11. *CVPR Workshops*. https://doi.org/10.1109/CVPRW50498.2020.00113
6. Tsyganskaya et al. (2018). *Int. J. Remote Sensing*. https://doi.org/10.1080/01431161.2017.1420938
7. Rahman and Di (2020). *Agriculture*. https://doi.org/10.3390/agriculture10040131
8. Kwak et al. (2014). *IGARSS 2014*. https://doi.org/10.1109/IGARSS.2014.6947641
9. Dang et al. (2024). *Remote Sensing*. https://doi.org/10.3390/rs16091527
10. Abadie, Diamond and Hainmueller (2007). NBER working paper. https://doi.org/10.3386/w12831
11. Xu (2017). *Political Analysis*. https://doi.org/10.1017/pan.2016.2
12. Brodersen et al. (2015). *Annals of Applied Statistics*. https://doi.org/10.1214/14-AOAS788
13. Serra-Burriel et al. (2021). *Remote Sensing of Environment*. https://doi.org/10.1016/j.rse.2021.112649
14. Chen et al. (2021). *Chilean J. Agricultural Research*. https://doi.org/10.4067/S0718-58392021000200191
15. Kakhani et al. (2024). *Remote Sensing*. https://doi.org/10.3390/rs16030438
16. Chauhan et al. (2019). *ISPRS J. Photogrammetry and Remote Sensing*. https://doi.org/10.1016/j.isprsjprs.2019.03.005
17. Chauhan et al. (2020). *Remote Sensing of Environment*. https://doi.org/10.1016/j.rse.2020.111804
18. Wang et al. (2020). *Sensors*. https://doi.org/10.3390/s20247346

[p1]: https://www.pib.gov.in/PressReleasePage.aspx?PRID=1941597
[p2]: https://pib.gov.in/PressReleasePage.aspx?PRID=2289028
[c1]: https://cropin.com/segments/crop-insurance
