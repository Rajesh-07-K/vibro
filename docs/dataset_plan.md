# Dataset plan

Nothing here has been downloaded in Phase 1 except village boundaries. Terms were read on the linked official pages on
31 Dec 2026. "Not stated" means the page did not say, so confirm before use.

| Dataset | Access | Terms | Coverage | Resolution | Intended use | Main limitations |
|---|---|---|---|---|---|---|
| [Sentinel-1 GRD][s1] | Earth Engine | Copernicus Sentinel terms | Oct 2014 to present | 10 m pixels | VV/VH: transplanting, inundation, structure | Flooding under dense canopy is ambiguous; orbit changes mix geometries |
| [Sentinel-2 SR][s2] | Earth Engine | Copernicus Sentinel terms | Mar 2017 to present; early L2 coverage incomplete | 10, 20, 60 m | NDVI, LSWI, red edge: vigour, recovery | Monsoon cloud: every scene from 16 to 26 Oct 2025 was at least 95% cloud at the pilots |
| [Copernicus DEM][dem] | Earth Engine | Free licence with exclusions for two countries | Acquired 2010-2015 | 30 m | Relative elevation, drainage | Surface model; vertical error is large against delta relief. The GLO30 asset is deprecated: use `COPERNICUS/DEM/GLO30_2024_1` |
| [ERA5-Land daily][era] | Earth Engine | Copernicus licence, attribution required | 1950 to about a week ago | about 11 km | Temperature, soil moisture, rainfall context | One cell covers whole villages; three evaporation bands have a known swap |
| [NASA POWER][pow] | Open API, no key stated | Not stated | 1981 to near real time | 0.5° regional grid | Radiation, growing degree days | Coarse; 20 parameters per point request |
| [IMD gridded rainfall][imd] | Yearly NetCDF download | Not stated; citation of Pai et al. (2014) requested | 1901 to 2024 or 2025 (page is inconsistent) | 0.25° | Rainfall anomaly, event dating | Daily, coarse. Ask IMD about reuse |
| [SICKLE][sic] | Google Form request | **Not stated**: ask the authors | Imagery Jan 2018 to Mar 2021 | Labels at 3, 10, 30 m | Paddy, phenology and yield baseline in the delta | No flood damage labels described; ends before the 2025 floods |
| [NISAR L-band][nis] | ASF search; S-band through ISRO Bhoonidhi | Not stated on page | Beta: subset of Oct 2025 to Jan 2026. Provisional: from 17 Jun 2026. Validated: from 21 Oct 2026 | Product dependent | Inundation under canopy, lodging | Short record, with a gap 27 Jul to 10 Aug 2026; few pre-flood baselines |
| [TN digital crop survey](https://www.tnagrisnet.tn.gov.in/ARS/dcs/reportTalukWise/2/Nagapattinam/Agriculture) | Public web report | Not stated | Rabi 2024, Kharif and Summer 2025 listed | Village | Paddy area per village | Totals only, no field locations; village spellings differ from LGD |
| Government field records | Written request to the Agriculture and Revenue departments | Set by the department | To be agreed | Survey number | Sown area, variety, official loss assessment | Needs permission |
| Insurance records | Data-sharing agreement with the insurer or department | Set by the agreement | To be agreed | Insurance unit | Comparing attribution with decisions | Confidential; needs the `insurance_record_linkage` consent purpose |
| Ground truth | This project's survey | Farmer consent | From first survey | Field | Labels and validation | Small sample; see the procedure |

**Labels** come only from ground truth, SICKLE (paddy, phenology, yield) and authorized official records. Satellite-derived
flood maps are features, never labels.

**Licensing risk:** the Earth Engine registration is noncommercial and ends on 30 June 2028. Operational use by an insurer
would probably need a commercial licence. Settle this before any insurance deployment.

[s1]: https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S1_GRD
[s2]: https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED
[dem]: https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_DEM_GLO30
[era]: https://developers.google.com/earth-engine/datasets/catalog/ECMWF_ERA5_LAND_DAILY_AGGR
[pow]: https://power.larc.nasa.gov/docs/services/api/temporal/daily/
[imd]: https://www.imdpune.gov.in/cmpg/Griddata/Rainfall_25_NetCDF.html
[sic]: https://github.com/Depanshu-Sani/SICKLE
[nis]: https://nisar-docs.asf.alaska.edu/availability-overview/
