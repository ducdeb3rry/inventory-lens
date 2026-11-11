# Research: cited sources for the 3PL Defaults

- Date: 2026-11-06
- Issue: [ducdeb3rry/inventory-lens#4](https://github.com/ducdeb3rry/inventory-lens/issues/4)
- Decision context: [ADR-0003: the v1 Defaults target the 3PL warehouse operator](../adr/0003-v1-defaults-target-3pl-operator.md) (also [ADR-0001](../adr/0001-deterministic-computation-llm-interprets.md): every number in the Defaults is applied by deterministic code)

## Scope

This document collects the sources behind the starting values that the v1 Defaults and the Policy Library need, from the point of view of an Analyst at a 3PL distribution center (slotting, cycle counting, labour, space). It covers seven values: ABC cut-offs when the ABC Basis is units picked, XYZ variability thresholds and demand period, FSN windows, Lifecycle Class thresholds (New and Obsolete), cycle-count frequency per class, Storage Zone assignment, and the pick-face replenishment approach per class. Every proposed value either cites a primary source (standards body, WMS vendor documentation, original academic work, regulation) or is marked "convention, no source". Where a source was located but could not be opened in this session, it is marked "not verified". No engine code is written here. The Proposed Defaults table is meant to become Defaults entries. The issue body names "tickets 5 and 15" as the consumers, but GitHub #5 and #15 are about Excel/Parquet and Segmentation Levels. The issue bodies seem to number tickets two lower than GitHub does (#7 and #18 call this research "ticket 2"), so the real consumers appear to be #7 (versioned Defaults file), #11 (XYZ, FSN), #12 (Data Treatments and Lifecycle Classes) and #18 (Class Policies and the Policy Library).

### Source-access notes

- Opened and read in full or in the cited section: Bartholdi & Hackman (PDF, release 0.98.1), SAP Help Portal pages (EWM ABC Analysis, EWM Slotting, EWM Replenishment Control, MM-IM cycle counting, SAP Best Practices cycle-counting indicator, SCM/APO ABC/XYZ), Microsoft Learn (Dynamics 365 Supply Chain Management cycle counting, replenishment, warehouse slotting; Business Central ABC pages), Oracle documentation (Inventory User's Guide R12.1 ABC and cycle counting chapters; WMS Cloud Implementation and Configuration Guide 26A), and eCFR (21 CFR 205.50, 21 CFR 1304.11).
- Located but not opened: anything behind a paywall or a bot check (Taylor & Francis / JORS, Emerald, EUR-Lex returned a challenge page), the ASCM/APICS Dictionary (members only), Heskett (1963), and the textbooks by Frazelle and by Silver, Pyke & Thomas. These are marked "not verified" wherever they appear.

---

## 1. ABC cut-offs when the ABC Basis is units picked

### What the sources say

- **The operator view is legitimate and documented.** Bartholdi & Hackman reject the idea that ABC means dollar volume. They write that "It is a popular misconception that an ABC analysis refers exclusively to the ranking of skus by dollar-volume … dollar-volume will be of little interest to us because it represents a financial perspective, while we are interested mainly in efficient warehouse operations" (Bartholdi & Hackman, §14.2.1, p. 234). This supports ADR-0003.
- **80/20 is folklore.** The same section describes the 80-20 split as "encoded in folklore by various rules-of-thumb" (p. 234). It does not give cut-offs as a standard.
- **A WMS vendor ships 80/15/5 on pick activity.** SAP EWM's ABC Analysis "allows you to categorize the importance of products based on confirmed warehouse tasks". Its worked example ranks Items by "the number of pick warehouse tasks or the quantity in the pick warehouse tasks" and sets A = 80%, B = 15%, C = 5% of pick warehouse tasks, which gives cumulative limits of 80% and 95% (SAP, *ABC Analysis*, SAP S/4HANA 2025 EWM docs). The same page states the boundary rule: an Item whose share takes the running total past a limit goes to the next class ("Adding the percentage of PROD2 already exceeds the limit of 80%, so PROD2 is put into category B"). An Item with zero tasks goes to C.
- **Value-based cut-offs (inventory-owner perspective).** Microsoft's Business Central guidance gives A = 10–20% of stock volume with 50–70% of stock value, B = 20%/20%, and C = 60–70%/10–30% (Microsoft, *Setup best practices: reordering policies*). Its ABC report uses user-set percentages "for example, A = 50, B = 30, C = 20 … of total sales value" (Microsoft, *Item - ABC Analysis (report)*). The ASCM/APICS Dictionary's ABC classification entry is widely quoted with the same 10–20% / 50–70% figures, but this was **not verified** (the dictionary is members only).
- **Cutting by share of volume vs share of Items.** Oracle Inventory lets the class boundary be set either by "% Items", "the percent of number of items compiled", or by "% Value", "the percent of total compile value" (Oracle, *Inventory User's Guide* R12.1, ABC Analysis, "Defining ABC Assignment Groups / Assigning items"). Its compile criteria include "Historical usage quantity" and "Historical number of transactions" as well as value-based criteria. Both of those work without unit cost.
- **Hits-based ranking is what drives picking labour.** "Most of the labor in a warehouse operations is devoted to order-picking and so it is useful to rank skus by the number of times they were picked during some recent interval" (Bartholdi & Hackman, p. 234). Their tables show that the top Items by cartons, by picks and by pieces are different lists (Tables 14.1–14.3). For deciding what goes forward, the model ranks Items by Hits divided by the square root of flow (p_i/√f_i), not by flow (units or cube) alone (§8.4.1, Theorem 8.7, p. 114).
- **Units must be comparable.** "If demand is to be analyzed, it must be normalized into cases or pallets so that there is a common basis for comparison" (Bartholdi & Hackman, §14.2.3, p. 241). Units picked across Items with different units of measure (eaches vs cases) are not directly comparable.
- **Look-back window.** Bartholdi & Hackman only say "some recent interval". Their examples use 3 weeks and one year (pp. 234–236). They list seasonality as a basic profile item (p. 234), so a window shorter than a year can miss seasonal Items.

### Alternatives and proposed choice

| Option | For | Against |
|---|---|---|
| 80/15/5 cumulative share of units picked (proposed) | Documented by a WMS vendor for pick-activity ABC (SAP EWM); matches the 80-20 rule of thumb | Still a choice, not a law (Bartholdi & Hackman call 80-20 folklore) |
| 70/20/10 | Common in practice | convention, no source |
| Share of Items (for example, top 20% of Items = A) | Fixed class sizes help when capacity is planned per Item (golden-zone slots) | Ignores how skewed demand is; supported by Oracle as a mechanism, but no source proposes it as the operator default |
| Value-based 10–20% / 50–70% | Textbook default | Inventory-owner perspective; needs unit cost that WMS exports usually lack (ADR-0003) |

**Proposal:** cut on cumulative share of volume on the ABC Basis, with limits of 80% and 95%, and use SAP's boundary rule. Reasons from the operator's side: it is the only pick-activity cut-off found in primary vendor documentation; it works the same way for units picked and for Hits (SAP offers both "number of pick warehouse tasks" and "quantity"); and a volume share stays meaningful across Clients with different degrees of skew. Look-back window: the last 52 weeks of Movements, or all history if shorter (convention, no source).

**ADR-0003 flag (tension, not a contradiction).** ADR-0003's reason for avoiding value is that unit cost is missing. That reason applies equally to Hits. For Storage Zone decisions the sources (Bartholdi & Hackman; SAP EWM slotting, which uses "number of order items" as an input) favour Hits over units picked. Units picked mostly drives replenishment workload (restocks ≈ flow / allocated space, Estimate 8.1, p. 101). This research therefore suggests keeping units picked as the ABC Basis default, which ADR-0003 and the glossary allow. However, the Storage Zone part of the Class Policy should prefer a Hits-based ABC whenever Movements carry order references, and units picked should be normalised to a common handling unit, or the Analyst warned, when units of measure are mixed. See Open questions.

---

## 2. XYZ: variability measure, thresholds, demand period, history, zero periods

### What the sources say

- **Measure.** SAP's APO documentation defines XYZ as "the calculation of a variance coefficient of consumption or sales in a specific time horizon", with "X – Very little variation, Y – Some variation, Z – The most variation". The planner sets the thresholds in an XYZ analysis profile (SAP, *ABC/XYZ Analysis*, SCM 7.0 EHP2). SAP IBP offers the coefficient of variation or its square. Per SAP Learning, an example sets X ≤ 0.3 and Y ≤ 0.7. That page was found through search and **not verified** (learning.sap.com was not reachable).
- **Thresholds.** No primary source found sets X/Y/Z cut-offs as a standard. Scholz-Reiter et al. (2012) apply ABC-XYZ in an industrial case, but the full text is paywalled and was **not verified**. Values of 0.5 and 1.0 are widely repeated in secondary material: **convention, no source**.
- **Zero-demand periods.** Syntetos, Boylan & Croston (2005) classify demand by the average inter-demand interval (ADI) and the squared coefficient of variation of non-zero demand sizes (CV²), with cut-offs ADI = 1.32 and CV² = 0.49 (smooth, intermittent, erratic, lumpy). This was **cited by citing works found via search; full text not verified** (JORS returned 403). The point that carries over: a CV computed over periods including zeros mixes how often an Item is picked with how much is picked each time.
- **Small numbers.** "If skus are unusually slow-moving … A statistical fluctuation in demand that is small in absolute terms might represent a huge percentage increase and so mislead analysis" (Bartholdi & Hackman, §14.2.3, p. 249).

### Perspective note (ADR-0003)

XYZ comes from demand planning on the inventory-owner side. SAP APO uses it to pick a forecast profile per ABC/XYZ cell, which serves the inventory owner's forecasting and safety stock. It carries over to the operator only partly. It does not help choose a Storage Zone, but it does help choose the pick-face replenishment approach: min/max suits steady pick demand, while erratic pick demand is better served by wave- or order-triggered replenishment (see §7). This is a reinterpretation, not a contradiction of ADR-0003.

### Proposed choice

- **Measure:** CV = σ / μ of pick quantity per period on the ABC Basis, over the XYZ window, with zero periods included. σ is the population standard deviation. The choice between population and sample σ must be fixed for determinism (ADR-0001); see Open questions.
- **Demand period:** ISO week. This is convention, no source. Reason: pick-face replenishment and labour plans work on daily and weekly cycles; 52 weekly points give a steadier CV than 12 monthly points; and short histories, common in 3PL exports, still produce enough periods. Alternative: calendar month, which smooths variation and suits owner-side planning.
- **Thresholds:** X ≤ 0.5, Y ≤ 1.0, Z > 1.0 on weekly buckets (convention, no source). The alternative 0.3/0.7 (SAP IBP example) is not verified; tighter cut-offs suit monthly buckets better, because weekly CVs run higher.
- **Window:** the same as ABC, the last 52 weeks (convention, no source).
- **Minimum history:** at least 13 weekly periods per Item, which matches the New threshold in §4. For the whole dataset, 26 weeks gives Feasible, 13–25 weeks gives Feasible with Caveats ("seasonality not visible"), and fewer than 13 gives Infeasible (convention, no source).
- **Intermittency:** record the ADI per Item as a diagnostic, and cite Syntetos et al. (2005, not verified) for the 1.32 line when Items are flagged as intermittent. Do not reclassify in v1.

---

## 3. FSN windows

### What the sources say

- **Recency-based (date of last movement).** SAP ERP's slow-moving-items analysis treats "the date of last usage" as the main criterion, with the look-back period in days entered when the report is run (SAP ERP 6.0 Help, *Slow-Moving Items*; MC46/MC50). This was **located via search, not verified** (the page redirects).
- **Consumption-to-stock ratio.** SAP S/4HANA's *Slow or Non-Moving Materials* app calls stock "non-moving" when "stock is not zero and no consumption postings occurred for a defined period". Its slow-moving indicator is consumption over the period divided by reference stock, scaled to a year. This was **located via search, not verified** (the page renders client-side and could not be fetched).
- **Turnover cut-offs (F: TOR > 3, S: 1–3, N: < 1)** appear in small regional case-study papers. No authoritative origin was found: **convention, no source**. Turnover also needs Stock Snapshots, which are optional in the Canonical Model.
- No standards-body or vendor source defines numeric F/S/N windows. All numeric values below are **convention, no source**.

### Proposed choice

Base FSN on how often an Item moves, computed from pick Movements alone, so that it works without Stock Snapshots and matches the glossary definition of FSN ("by how often they move"):

- **FSN window:** the last 26 weeks (182 days).
- **Movement frequency:** the share of weeks in the window with at least one pick Movement for the Item.
- **F:** ≥ 50% of weeks. **S:** > 0% and < 50%. **N:** no pick Movement in the window.
- Alternatives: recency (F: last pick ≤ 30 days ago, S: 31–182 days, N: > 182 days), which is simpler but one pick resets it; or turnover (needs Stock Snapshots).

---

## 4. Lifecycle Class thresholds (New, Obsolete) and how they interact with FSN

### What the sources say

- **New Items distort ABC.** Oracle's documentation gives the case of "a relatively new item … ranked toward the bottom of your ABC Descending Value Report since it has very little transaction history on record". It tells the user to reclassify such Items by hand (Oracle, *Inventory User's Guide* R12.1, "Updating ABC Item Assignments"). Bartholdi & Hackman list the "rate of introduction of new skus" as a basic profile measure because "it is difficult to maintain a rational storage policy when the population of skus changes quickly" (p. 234).
- **Obsolete / non-moving.** SAP's definitions above (no consumption for a defined period while stock is not zero) supply the rule but leave the period open (not verified, see §3). Accounting rules on the owner side (inventory write-downs) give no day count. No primary source sets N days: **convention, no source**.

### Proposed choice

- **New:** the Item's first Movement (any Movement Type, usually a receipt) is less than 13 weeks (91 days) before the end of the data. New Items are kept out of ABC, XYZ and FSN (convention, no source). Alternative: keep them in ABC with annualised volume.
- **Obsolete:** no pick Movement in the last 365 days, the Item's first Movement is 365 days old or more, and (if a Stock Snapshot exists) stock on hand is above zero. Obsolete Items are kept out of ABC, XYZ and FSN (convention, no source). Alternatives: 180 days (the same as FSN N, which would make N empty) or 730 days.
- **Order of assignment and interaction with FSN N:** assign New first, then Obsolete, then run the Segmentation Methods on the remaining Items. FSN N therefore means "no pick in the last 26 weeks, but not yet Obsolete": a review list to raise with the Client. Obsolete means at least a year without a pick. When history is shorter than 365 days, Obsolete cannot be assigned. The Feasibility Verdict should say so, and FSN N then covers the case.

---

## 5. Cycle-count frequency per class

### What the sources say

- **Vendors give the mechanism, not the numbers.**
  - SAP MM-IM: "Cycle Counting allows you to count fast-moving items more frequently than slow-moving items". Categories A, B, C, D have intervals set in Customizing, and the categories can be assigned by ABC analysis "according to consumption or requirements" (SAP Help, *Cycle Counting Method of Physical Inventory*).
  - SAP's Best Practices test script for warehouse physical inventory (Vietnam localisation, 3BX_VN) sets A = 60, B = 120, C = 240 work days, with a buffer of 5 (SAP Best Practices, *Define Cycle Counting Indicator*). At about 240 work days a year that is roughly 4, 2 and 1 counts a year. It is example test data, not a recommendation.
  - Oracle Inventory: "Enter the number of times per year you want to count each item in this class". Oracle uses class size, count frequency and the workday calendar to schedule counts, and its example has "class A 52 times a year" (Oracle, *Inventory User's Guide* R12.1, Cycle Counting).
  - Dynamics 365: counts are created by plan ("the number of days before a warehouse location is counted again") or by a threshold when location quantity falls below a set value (Microsoft, *Cycle counting*).
- **Event-triggered counts.** Oracle WMS Cloud triggers counts on short picks ("Units allocated from active location are not present"), on alternative putaway locations, and on manual flags (Oracle WMS Cloud *Implementation and Configuration Guide* 26A, ch. 8, "Cycle Count Triggers", p. 66).
- **Regulation (floors, not 3PL-wide Defaults).**
  - US DEA: registrants "shall take a new inventory of all stocks of controlled substances on hand at least every two years" (21 CFR 1304.11(c)).
  - US FDA wholesale drug distribution: written procedures for "inventory … and for correcting all errors and inaccuracies in inventories", with no frequency (21 CFR 205.50(g)).
  - EU GDP Guidelines 2013/C 343/01, ch. 5: periodic stock reconciliation at defined intervals. **Not verified** (EUR-Lex bot check).
  - No IRS or GAAP text checked sets a cycle-count frequency. Counts for the Client's own financial audit are the Client's concern, not the operator's.
- **Benchmarks.** WERC *DC Measures* reports "inventory count accuracy by location" as a benchmark. It could be a Target KPI, but it gives no frequency. **Not verified** (report not opened).
- The common pattern A monthly / B quarterly / C annually appears in practitioner material and in some 3PL operators' own help pages, but has no traceable origin: **convention, no source**.

### Proposed choice

A = 12 counts a year, B = 4, C = 1, FSN N = 1, Obsolete = 1 (counted alongside the Client review), New = 1 count when the Item leaves New (all convention, no source). Every class also gets event-triggered counts: a count on a short pick and on a location reaching zero, following the Oracle WMS Cloud and Dynamics 365 mechanisms. The convention is preferred over SAP's 4/2/1 example because that example is test data, and because the operator's exposure to count errors grows with handling, so the busiest Items deserve the most counts. The proposal follows SAP's stated principle of counting fast movers more often. The frequency is keyed to the ABC class on the plan's ABC Basis; it is not value-based (ADR-0003).

---

## 6. Storage Zone assignment

### What the sources say

- **Principle.** "There is unanimous agreement in industry that the 'fastest-moving' SKUs should be stored in the most convenient locations", but "both engineering literature and practice disagree on what these terms mean" (Bartholdi & Hackman, §6.2.2, p. 63). For unit loads, the ranking is visits per storage location (turns), not total volume (p. 64–65).
- **Golden zone.** The goal is "putting popular and/or heavy items at waist level (the 'golden zone', from which it is easiest to pick)" (ch. 9, p. 141). Elsewhere: "store the skus so that the most picking takes place between waist and chest levels. (This is sometimes referred to as golden-zoning.)" (§9.3, p. 146). Frazelle, *World-Class Warehousing and Material Handling* (2002), is commonly cited for a waist-to-shoulder definition. **Not verified.**
- **Forward pick vs reserve.** "Especially large or slow-moving SKUs are better picked from the reserve area" (Fig. 8.4, p. 111). The Items with the strongest claim to the fast-pick area are those with the greatest p_i/√f_i, that is Hits per square root of flow (Theorem 8.7, p. 114).
- **Cube-per-order index (COI).** "The cube-per-order index of SKU i is volume of space v_i allocated to storing that SKU divided by the number of picks p_i, or the inverse of pick density". Bartholdi & Hackman cite Heskett (1963) and Kallina & Lynn (1976) for it (Q 8.53, p. 138). Heskett's original was **cited by Bartholdi & Hackman, not verified**.
- **Vendor practice.** SAP EWM slotting derives a storage section and bin type from "product data, requirement data, and packaging data". Its inputs include "requirement quantity" and "number of order items", and SAP recommends running it "periodically in the background" (SAP EWM 9.5, *Slotting*). SAP EWM's ABC Analysis maps A/B/C to storage section indicators SI0A/SI0B/SI0C (see §1).

### Proposed choice

- A → golden, B → standard, C → reserve. FSN N and Obsolete → reserve whatever their ABC class. New → standard until the Item is classed.
- When Hits are available, the ABC that drives Storage Zone should be Hits-based (ADR-0003 flag in §1).
- The class-to-zone mapping is convention, no source. The principle behind it is Bartholdi & Hackman §6.2.2, §8.4 and ch. 9.
- COI is the documented alternative when Item cube and stock on hand are known. Item cube is not in the Item Master today (Glossary gaps).
- Heavy Items at waist level (p. 141) belongs in Advice, since weight is not in the Canonical Model.

---

## 7. Pick-face replenishment approach per class

### What the sources say

- **Dynamics 365.** It offers wave demand, min/max, load demand and immediate replenishment. "Min/Max replenishment templates are the primary mechanism for maintaining optimal levels in picking locations … you can use demand replenishment as a supplement between Min/Max replenishment cycles". Min/max "typically … runs once every day to help guarantee that all picking locations are filled to the maximum level before picking starts". Min/max "can't replenish an empty location unless you set the location as the fixed location for the item" (Microsoft, *Replenishment overview*). D365 warehouse slotting builds demand from open orders and "can create replenishment work to bring the appropriate amount of inventory to each location" (Microsoft, *Warehouse slotting*).
- **SAP EWM.** Planned replenishment (triggered "when the stock is less than the minimum quantity"); order-related (based on open warehouse requests, "The maximum quantity can be exceeded"); automatic (on warehouse task confirmation); and direct ("only possible in fixed storage bin scenarios … started during a bin denial"). Picker-directed replenishment is recommended "if the reserve storage area is situated close to the picking area" (SAP EWM 9.0, *Replenishment Control*).
- **Oracle WMS Cloud.** Its trigger modes are Minimum Capacity, Percentage of Max, Reactive (RF scan) and Order Based. Locations are either permanent (item_assignment_type = P) or dynamic (D) (Oracle WMS Cloud *Implementation and Configuration Guide* 26A, ch. 10 pp. 103 ff., Location Master).
- **How much to hold forward.** The labour-minimising allocation gives each Item space in proportion to the square root of its flow. Under it "each unit of storage space is restocked at the same frequency" (Law of Uniform Restocking, Theorem 8.2, p. 105). The common Equal Time (days-of-supply) policy "require[s] the same total restocks … as Equal Space" (Theorem 8.3, p. 106). Minimum allocation should cover mean lead-time demand for the restock (§8.3.6, p. 110). An Item that goes forward at all needs at least c_r·f_i / (s·p_i) of space (Theorem 8.6, p. 113). The safety stock here is forward-area safety stock inside the warehouse (§8.5.2, p. 118), which is operator-side, not the Client's purchasing safety stock.

### Proposed choice (mapping is convention, no source; mechanisms cited above)

| Class | Pick location | Replenishment approach |
|---|---|---|
| A | Fixed | Min/max run daily before picking, plus wave- or order-triggered replenishment between cycles |
| B | Fixed | Min/max run daily |
| C | Dynamic, or none (pick from reserve) | Wave- or order-triggered only |
| Z (any ABC class) | As above | Wave- or order-triggered replaces min/max, since min/max assumes steady usage |
| FSN N, Obsolete | No pick face | Picked from reserve |
| New | Dynamic | Wave- or order-triggered until classed |

Pick-face quantities are not Defaults. The Class Policy states the approach, and the Advice may explain the square-root rule.

---

## Proposed Defaults

| Parameter | Applies to | Proposed value | Alternatives | Source(s) or "convention, no source" | Notes |
|---|---|---|---|---|---|
| ABC Basis | Segmentation Method: ABC | Units picked | Hits; cube moved; value | Glossary / ADR-0003; Bartholdi & Hackman p. 234 (Hits for picking labour) | See ADR-0003 flag in §1 |
| ABC cut-off rule | Segmentation Method: ABC | Cumulative share of volume on the ABC Basis | Share of Items | SAP EWM *ABC Analysis*; Oracle Inventory R12.1 ABC (% Items vs % Value) | |
| ABC cumulative limits | Segmentation Method: ABC | A ≤ 80%, B ≤ 95%, C = rest | 70/90; value-based 50–70% A | SAP EWM *ABC Analysis* (80/15/5 of pick warehouse tasks); 70/90: convention, no source | |
| ABC boundary Item | Segmentation Method: ABC | The Item that crosses a limit goes to the lower class | Item goes to the upper class | SAP EWM *ABC Analysis* example | Edge case: top Item alone > 80% (Open questions) |
| ABC window | Segmentation Method: ABC | Last 52 weeks, or all history if shorter | 13 weeks; full history | convention, no source (Bartholdi & Hackman: "some recent interval") | |
| ABC unit normalisation | Data Treatment | Warn when units of measure are mixed; normalise when a conversion is known | Ignore | Bartholdi & Hackman p. 241 | |
| XYZ measure | Segmentation Method: XYZ | CV = σ/μ of per-period pick quantity, zero periods included, population σ | CV²; sample σ | SAP SCM/APO *ABC/XYZ Analysis* (variance coefficient); σ type: convention, no source | |
| XYZ demand period | Segmentation Method: XYZ | ISO week | Calendar month | convention, no source | |
| XYZ thresholds | Segmentation Method: XYZ | X ≤ 0.5, Y ≤ 1.0, Z > 1.0 | 0.3 / 0.7 (SAP IBP example, not verified) | convention, no source | |
| XYZ window | Segmentation Method: XYZ | Last 52 weeks | 26 weeks | convention, no source | |
| XYZ minimum history | Method Requirements: XYZ | Item ≥ 13 weeks; dataset ≥ 26 weeks Feasible, 13–25 Feasible with Caveats, < 13 Infeasible | 52 weeks | convention, no source | |
| XYZ intermittency diagnostic | Segmentation Method: XYZ | Report ADI; flag ADI > 1.32 | None | Syntetos, Boylan & Croston 2005 (not verified) | |
| FSN window | Segmentation Method: FSN | Last 26 weeks | 13 or 52 weeks | convention, no source | |
| FSN rule | Segmentation Method: FSN | Share of weeks with ≥ 1 pick: F ≥ 50%, S > 0 and < 50%, N = 0 | Recency: 30 / 182 days; turnover > 3 / 1–3 / < 1 | convention, no source | |
| New | Lifecycle Class | First Movement < 91 days before data end | 182 days | convention, no source (rationale: Oracle R12.1, Bartholdi & Hackman p. 234) | Kept out of ABC, XYZ, FSN |
| Obsolete | Lifecycle Class | No pick ≥ 365 days, first Movement ≥ 365 days ago, stock > 0 if known | 180 / 730 days | convention, no source (rule: SAP *Slow or Non-Moving Materials*, not verified) | Kept out of ABC, XYZ, FSN |
| Cycle counts per year | Class Policy | A 12, B 4, C 1, FSN N 1, Obsolete 1, New 1 on exit | SAP example 60/120/240 work days; Oracle example A 52 | convention, no source (mechanism: SAP, Oracle, D365) | |
| Event-triggered counts | Class Policy | Short pick; location reaches zero (all classes) | None | Oracle WMS Cloud 26A p. 66; D365 *Cycle counting* | |
| Regulatory count floor | Class Policy (Handling Attribute) | Controlled substances ≥ every 2 years | — | 21 CFR 1304.11(c) | |
| Storage Zone | Class Policy | A golden, B standard, C reserve; N/Obsolete reserve; New standard | COI ranking | convention, no source (principle: Bartholdi & Hackman §6.2.2, §8.4, ch. 9) | Prefer Hits-based ABC |
| Pick location type | Class Policy | A, B fixed; C, New dynamic; N/Obsolete none | All dynamic | convention, no source (mechanism: SAP EWM, D365, Oracle WMS Cloud) | |
| Replenishment approach | Class Policy | See table in §7 | All min/max | convention, no source (mechanism: D365, SAP EWM, Oracle WMS Cloud) | |
| Slow / non-moving review | Class Policy | FSN N and Obsolete raised with the Client | — | convention, no source | |
| HML Cut-offs | Segmentation Method: HML | By unit price (unit cost where no unit price is mapped): H when fewer than 10% of the Items with a price are priced above it, M fewer than 30%, L the rest and Items with no price | Bands of money per currency | convention, no source | Added with issue #13; not researched here |

---

## Open questions

1. **ABC Basis default vs Storage Zone.** Should the Storage Zone part of the Class Policy use a Hits-based ABC when order references exist, even though the plan's ABC Basis default is units picked? (§1, ADR-0003 flag.)
2. **Top-Item edge case.** If the top-ranked Item alone exceeds 80% of volume, SAP's boundary rule would put it in B. Should the top Item always be A?
3. **Population vs sample σ** for XYZ. It must be fixed for determinism (ADR-0001).
4. **New Items in ABC.** Keep them out (proposed), or include them with annualised volume?
5. **Segmentation Level.** Storage Zones are shared across Clients, so warehouse-wide ABC fits slotting. Client contracts may expect per-Client cycle-count classes. Should the Class Policy for cycle counting follow the Segmentation Level?
6. **Golden zone capacity.** Locations are optional in the Canonical Model, so v1 cannot check whether the A class fits the golden zone. Should the Analyst be asked for capacity in the Interview?
7. **Obsolete horizon.** Is 365 days right for 3PL storage contracts, or do Clients' aged-stock terms (often quoted at 180 or 365 days, not verified) call for a Client-specific value?
8. **Paywalled sources.** Should someone with access verify Syntetos et al. (2005), Scholz-Reiter et al. (2012), Heskett (1963), Frazelle (2002) and the ASCM Dictionary before the Defaults are versioned?

## Glossary gaps

- **Pick face / pick location** (forward location an Item is picked from), and **fixed vs dynamic** pick location. Used in the Class Policy definition but not defined.
- **Cycle count**. Used in the Class Policy definition but not defined.
- **Look-back window** and **demand period** (the PRD uses "demand period"; FSN and ABC need a window).
- **Cut-off** (ABC limits).
- **Restock / internal replenishment** (pick-face replenishment from reserve, as distinct from the Client's purchasing).
- **Item cube, dimensions and weight**. Needed for the cube-per-order index and for "heavy Items at waist level"; the Item Master lists only code, description, category and unit cost.
- **Unit of measure** (eaches vs cases), needed for the units-picked normalisation Data Treatment.
- **Short pick** (trigger for event-based counts).
- **Intermittent demand / ADI** (the XYZ diagnostic).

## References

All URLs accessed 2026-11-06.

1. Bartholdi, J. J. III & Hackman, S. T. *Warehouse & Distribution Science*, release 0.98.1, 2019. Georgia Tech. https://www.warehouse-science.com/book/editions/wh-sci-0.98.1.pdf — §6.2.2 pp. 63–65; Estimate 8.1 p. 101; Theorems 8.2–8.3 pp. 105–106; §8.3.6 p. 110; §8.4 pp. 111–115; §8.5.2 p. 118; Q 8.53 p. 138; ch. 9 p. 141; §9.3 p. 146; §14.1–14.2 pp. 234–249.
2. SAP. *ABC Analysis* (Extended Warehouse Management), SAP S/4HANA, version 2025.002. https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/9832125c23154a179bfa1784cdc9577a/8185e8e4c4e349aab86f070b808e3fd9.html
3. SAP. *Slotting*, SAP EWM 9.5. https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/4bc46aed5a304b41e10000000a42189e.html
4. SAP. *Replenishment Control*, SAP EWM 9.0. https://help.sap.com/saphelp_ewm900/helpdata/en/fb/4017416584f06fe10000000a1550b0/content.htm
5. SAP. *Cycle Counting Method of Physical Inventory*, MM-IM (3.6 / 4.6C). https://help.sap.com/doc/682eb853dcfcb44ce10000000a174cb4/3.6/en-US/7861bd534f22b44ce10000000a174cb4.html
6. SAP Best Practices. *Define Cycle Counting Indicator*, Warehouse Physical Inventory (3BX_VN). https://help.sap.com/docs/s4hana-cloud-best-practices/warehouse-physical-inventory-3bx-vn/define-cycle-counting-indicator
7. SAP. *ABC/XYZ Analysis*, SCM 7.0 EHP2 (APO Demand Planning). https://help.sap.com/saphelp_SCM700_ehp02/helpdata/en/4d/33d92edb9e00d3e10000000a42189b/content.htm
8. SAP. *Slow-Moving Items* (ERP 6.0) and *Slow or Non-Moving Materials* (S/4HANA). https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/91b21005dded4984bcccf4a69ae1300c/276b1b645ec64e808e430b363d6efd6b.html — not verified.
9. Microsoft. *Cycle counting*, Dynamics 365 Supply Chain Management, updated 2026-10-09. https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/cycle-counting
10. Microsoft. *Replenishment overview*, Dynamics 365 Supply Chain Management, updated 2025-11-20. https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/replenishment
11. Microsoft. *Warehouse slotting*, Dynamics 365 Supply Chain Management. https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/warehouse-slotting
12. Microsoft. *Setup best practices: reordering policies*, Business Central, updated 2026-03-17. https://learn.microsoft.com/en-us/dynamics365/business-central/setup-best-practices-reordering-policies
13. Microsoft. *Item - ABC Analysis (report)*, Business Central, updated 2026-05-27. https://learn.microsoft.com/en-us/dynamics365/business-central/reports/report-723
14. Oracle. *Oracle Inventory User's Guide*, Release 12.1, ABC Analysis chapter. https://docs.oracle.com/cd/E18727_01/doc.121/e13450/T291651T292407.htm
15. Oracle. *Oracle Inventory User's Guide*, Release 12.1, Cycle Counting chapter. https://docs.oracle.com/cd/E18727_01/doc.121/e13450/T291651T292438.htm
16. Oracle. *Oracle Warehouse Management Cloud Implementation and Configuration Guide*, Release 26A (G47796-02), 2026. https://docs.oracle.com/en/cloud/saas/warehouse-management/26a/owmim/implementation-and-configuration-guide.pdf — ch. 8 p. 66; ch. 10 pp. 103 ff.
17. US Code of Federal Regulations, 21 CFR 1304.11 *Inventory requirements*. https://www.ecfr.gov/current/title-21/section-1304.11
18. US Code of Federal Regulations, 21 CFR 205.50 *Minimum requirements for the storage and handling of prescription drugs*. https://www.ecfr.gov/current/title-21/section-205.50
19. European Commission. *Guidelines of 5 November 2013 on Good Distribution Practice of medicinal products for human use* (2013/C 343/01), ch. 5. https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:52013XC1123(01) — not verified.
20. Syntetos, A. A., Boylan, J. E. & Croston, J. D. "On the categorization of demand patterns". *Journal of the Operational Research Society* 56(5), 495–503, 2005. https://doi.org/10.1057/palgrave.jors.2601841 — not verified.
21. Scholz-Reiter, B., Heger, J., Meinecke, C. & Bergmann, J. "Integration of demand forecasts in ABC-XYZ analysis: practical investigation at an industrial company". *International Journal of Productivity and Performance Management* 61(4), 445–451, 2012. https://doi.org/10.1108/17410401211212689 — not verified.
22. Heskett, J. L. "Cube-per-order index — a key to warehouse stock location". *Transportation and Distribution Management* 3, 27–31, 1963. Cited by Bartholdi & Hackman, not verified.
23. Kallina, C. & Lynn, J. "Application of the cube-per-order index rule for stock location in a distribution warehouse". *Interfaces* 7(1), 37–46, 1976. Cited by Bartholdi & Hackman, not verified.
24. Hackman, S. T. & Rosenblatt, M. J. "Allocating items to an automated storage and retrieval system". *IIE Transactions* 22(1), 7–14, 1990. Cited by Bartholdi & Hackman, not verified.
25. Frazelle, E. H. *World-Class Warehousing and Material Handling*. McGraw-Hill, 2002. Not verified.
26. ASCM. *ASCM Supply Chain Dictionary*, entry "ABC classification". https://www.ascm.org/ — not verified (members only).
27. WERC. *DC Measures* annual benchmarking report. https://werc.org/ — not verified.
