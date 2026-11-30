# Inventory Lens

An AI consultant that works out what inventory data an organization has, what it wants from that data, and which inventory segmentation approaches are feasible and suitable for it.

## People

**Analyst**:
The person using Inventory Lens: a supply-chain, inventory or finance practitioner who knows the business domain but is not expected to know statistics or data science.
_Avoid_: User, customer, operator

**Client**:
The company that owns the stock a 3PL operator holds and handles on its behalf.
_Avoid_: Owner, depositor, customer

## Discovery

**Discovery**:
The whole process by which Inventory Lens comes to understand an organization's data and goals, covering Profiling, the Interview, and Confirmation.
_Avoid_: Onboarding, assessment, intake

**Workspace**:
The folder in the Analyst's project that holds everything Discovery and Segmentation Runs produce for one organization.
_Avoid_: Project, session, store

**Data Source**:
A file or connection the Analyst points Inventory Lens at, which holds inventory-related data such as item master data or transaction history.
_Avoid_: Dataset, input, feed

**Data Update**:
New files the Analyst brings to an existing Workspace as more of the same organization's data: a newer export that replaces a Data Source, or, for Movements and Stock Snapshots, a file appended beside their Data Sources, such as the next month's export. Inventory Lens measures them against what the Workspace's Data Sources held when the Field Mapping was confirmed (their columns, the Clients and Items they have in common, how their dates relate), the LLM proposes from those measurements whether they update this Workspace or are another organization's files that belong in a new one, and only the Analyst's Confirmation makes them a Data Update. An appended file is the newer file: where it covers days the others already cover, Inventory Lens measures the overlap (the days, and the rows that look identical) and the Analyst either keeps the newer file for those days or cancels; both are never kept, and no duplicate is removed on Inventory Lens's own account. What the Analyst gave is kept; what depends on the data is done again.
_Avoid_: Refresh, reload, re-import, data sync, new version

**Canonical Model**:
The fixed shape every Data Source is mapped into: an Item Master, Movements, and optional Stock Snapshots and Locations. Movements and Stock Snapshots may come from several Data Sources, appended in the order they were added to the Workspace; the Item Master and Locations come from one Data Source each.
_Avoid_: Schema, data model, standard format

**Item Master**:
The list of Items with their descriptive attributes, such as code, description, category and unit cost.
_Avoid_: Product master, material master, catalogue

**Movement**:
One recorded quantity of an Item moving on a date, with its Movement Type and, where known, the order and line it belongs to.
_Avoid_: Transaction, event, line

**Movement Type**:
What kind of Movement it is: receipt, pick, internal move, adjustment or return. Only picks count as demand by default.
_Avoid_: Transaction type, reason code

**Hit**:
One order line picked for an Item, regardless of quantity.
_Avoid_: Pick, visit, line count

**Handling Attribute**:
A physical or regulatory property of an Item that limits where and how it may be stored, such as hazardous, temperature-controlled or high-security.
_Avoid_: Criticality, storage class

**Unit of Measure**:
The unit an Item's quantities are counted in, such as each, inner or case. Units picked are only comparable across Items counted in the same Unit of Measure.
_Avoid_: UoM, pack, unit

**Cube**:
The space one unit of an Item takes up, worked out from its dimensions.
_Avoid_: Volume, size

**Stock Snapshot**:
The quantity of an Item on hand at a location on a given date.
_Avoid_: Inventory level, balance, on-hand report

**Site**:
A warehouse, distribution center or store where Items are held, as a Movement names it. A Site is never a bin or slot inside it: that is a Location.
_Avoid_: Facility, plant, node, depot

**Location**:
A storage position inside a Site, such as a bin or slot, where an Item's stock is put away or picked. A Location is never a Site, so it never identifies a Stocking Point.
_Avoid_: Bin, slot, position

**Field Mapping**:
Which column of which Data Source supplies each field of the Canonical Model. Inventory Lens proposes it and the Analyst confirms it. Data Sources appended to one part share its Field Mapping, so each must have every column it maps.
_Avoid_: Column mapping, schema mapping

**Profiling**:
Inventory Lens inspecting Data Sources directly to infer their structure, content and quality, before asking the Analyst anything.
_Avoid_: Scanning, data audit

**Target KPI**:
An inventory performance indicator the Analyst cares about, such as turnover or fill rate, captured in the Interview to shape the Segmentation Plan. Inventory Lens does not compute it.
_Avoid_: Metric, goal

**Interview**:
The questions Inventory Lens asks the Analyst about what Profiling cannot infer, such as business objectives, constraints and preferences.
_Avoid_: Questionnaire, survey, chat

**Interview Topic**:
One area the Interview must cover, such as objectives, operating model or criticality. Each is marked covered, inferred from data, or not applicable before Discovery is complete.
_Avoid_: Question, section, step

**Discrepancy**:
A conflict between what Profiling measured and what the Analyst stated, for example about how much history exists. The measured value is used, and the Analyst is shown the Discrepancy and asked to check it and confirm.
_Avoid_: Conflict, mismatch, inconsistency

**Confirmation**:
The Analyst explicitly agreeing, or correcting, what Inventory Lens has inferred about their data and situation. Only the Analyst gives it, never the LLM on their behalf.
_Avoid_: Validation, approval, sign-off

**Weekly Check**:
The scheduled job that looks in a Workspace's Export Folder for a newer export and measures it as a Data Update waiting for the Analyst's Confirmation. It involves no LLM and changes nothing in the Workspace.
_Avoid_: Sync, refresh, auto-update, scheduled run

**Export Folder**:
The folder a Workspace's newer exports arrive in, such as one a mail rule saves attachments to, which the Weekly Check looks in. Each Workspace has at most one, and it is not the Workspace folder itself.
_Avoid_: Inbox, drop folder, watched folder

**Data Landscape**:
Inventory Lens's confirmed understanding of what data an organization has, how it is structured, and how complete and reliable it is.
_Avoid_: Data inventory, data map, schema

**Measure**:
One quantity Inventory Lens computes from the data through the confirmed Field Mapping, such as the days of history or the number of Clients. Only measured values count, never what the Analyst stated.
_Avoid_: Metric, statistic, figure, KPI

**Data Landscape Summary**:
The Data Landscape as measured: each mapped part of the Canonical Model with its Data Source (or each of its appended Data Sources, with the first and last date it covers), and each Measure with its value. It is what the Analyst confirms and what Discrepancies are checked against.
_Avoid_: Profile, overview, data report

**Discovery Report**:
The deliverable of Discovery: the Data Landscape, an assessment of data quality, which Segmentation Methods are feasible, and which are recommended.
_Avoid_: Assessment report, findings, summary

## Segmentation

**Item**:
A distinct stocked product, identified by its Client together with its item code, across all Sites and Locations.
_Avoid_: SKU, product, material, part

**Stocking Point**:
An Item held at one Site, such as a warehouse or store, identified by its Client, its item code and the Site.
_Avoid_: SKU-location, item-location, node

**Segmentation Level**:
What a Segmentation Run classes and across what scope: Items warehouse-wide (every Item against all the others), Items within each Client (each Client's Items against each other), or Stocking Points (each Site's Stocking Points against each other). It is chosen in the Segmentation Plan, with Items warehouse-wide as the default.
_Avoid_: Granularity, grain

**Method Requirements**:
The data a Segmentation Method needs in order to be applied, such as required fields and minimum history.
_Avoid_: Prerequisites, preconditions

**Feasibility Verdict**:
Whether the Data Landscape meets a Segmentation Method's Method Requirements: Feasible, Feasible with Caveats, or Infeasible with a stated reason. The Analyst may override an Infeasible verdict, and the Override is recorded in the Segmentation Plan.
_Avoid_: Eligibility, readiness score

**Override**:
The Analyst's decision, recorded in the Segmentation Plan with their reason, to apply a Segmentation Method despite an Infeasible Feasibility Verdict. It holds only while the method is Infeasible for the reason that was overridden.
_Avoid_: Exception, waiver, bypass, force

**Segmentation Method**:
A rule for sorting items into classes along one dimension. The supported methods are ABC, XYZ, VED, FSN and HML.
_Avoid_: Technique, algorithm, model

**ABC**:
A Segmentation Method that classes items by their share of the total on the ABC Basis, such as their share of all units picked.

**ABC Basis**:
The measure ABC ranks items by: units picked (the default), Hits, cube moved, or value.
_Avoid_: ABC criterion, ranking metric

**XYZ**:
A Segmentation Method that classes items by how variable their demand is.

**VED**:
A Segmentation Method that classes items as Vital, Essential or Desirable by how critical they are to the Client's service commitments.

**Criticality Rule**:
A rule, captured in the Interview, that gives a VED class to every item matching a condition (for example, "all Safety items are Vital").

**FSN**:
A Segmentation Method that classes items as Fast-, Slow- or Non-moving by how often they move.

**HML**:
A Segmentation Method that classes items as High, Medium or Low by unit price.

**Combined Segmentation**:
Two or more Segmentation Methods applied together so that each item gets a joint class, such as ABC-XYZ's "AX".
_Avoid_: Matrix, cross-classification, multi-criteria segmentation

**Cut-off**:
A boundary value that separates one class from the next in a Segmentation Method or Lifecycle Class, such as 80% of cumulative units picked for ABC A, or a coefficient of variation of 0.5 for XYZ X.
_Avoid_: Threshold, breakpoint, limit

**Look-back Window**:
The span of the most recent history a Segmentation Method considers, such as the last 26 weeks for FSN.
_Avoid_: Window, horizon, history period

**Demand Period**:
The length of time demand is grouped into, such as a week, when measuring how much an Item's demand varies.
_Avoid_: Bucket, time grain, interval

**Defaults**:
The versioned, source-cited starting values Inventory Lens uses for method parameters, Method Requirements, Data Treatments and the Policy Library. Each Segmentation Plan records which version of the Defaults it was built from.
_Avoid_: Settings, presets, config

**Data Treatment**:
A stated rule in the Segmentation Plan for handling one kind of data issue, such as returns, negative quantities, outliers or internal transfers.
_Avoid_: Cleaning, preprocessing, fix

**Lifecycle Class**:
A class, New or Obsolete, given to Items whose history is too short or has stopped, which keeps them out of methods that would misclassify them.
_Avoid_: Pseudo-class, exclusion, status

**Segmentation Plan**:
The editable record of which Segmentation Methods and Combined Segmentations to apply and with which parameters, each with the reasoning behind it. Inventory Lens proposes it from Discovery; the Analyst may change it.
_Avoid_: Settings, configuration, preferences

**Left-out Method**:
A Segmentation Method the Segmentation Plan does not apply, recorded with who left it out: Inventory Lens, because it is Infeasible, or the Analyst, whose reason stands whatever its Feasibility Verdict becomes.
_Avoid_: Excluded method, disabled method, dropped method

**Segmentation Run**:
Applying a Segmentation Plan to the data to give each item its class. It happens only when the Analyst explicitly asks for it. Every Segmentation Run is kept, together with the plan it used and a fingerprint of the Data Sources.
_Avoid_: Analysis, execution, job

**Run Comparison**:
Comparing two Segmentation Runs, by default the latest against the one before it, or any two the Analyst names. For each method and Combined Segmentation it gives a from-to grid of Class Changes and counts the Items that are new in or gone from the later run, and it names every plan choice that differs between the two plans, so that a change the plan caused is never presented as a change in the data. It does not compare runs whose Segmentation Levels make their rows unmatchable (Items against Stocking Points). The Item list is written to `class_changes.csv` and `class_changes.xlsx` in the later run's folder, never into the chat.
_Avoid_: Diff, delta report, run history, trend

**Class Change**:
An Item's class (or a Stocking Point's), in a method or Combined Segmentation, in the earlier run of a Run Comparison and in the later one, when the two differ. An Item that is in only one of the two runs is new or gone, not a Class Change.
_Avoid_: Migration, movement, transition, reclassification

**Output Language**:
The language of `classes.xlsx`, English or Vietnamese: its column headers, sheet names, percentages and Glossary Sheet. It is asked once per Workspace, when the Analyst first asks for a Segmentation Run, stored in the Workspace, and the Analyst can change it later; a kept run's `classes.xlsx` is then written again from the run's saved results. It is separate from the language the Analyst chats in. `classes.csv`, the YAML files and the Markdown files stay in English.
_Avoid_: Locale, display language, report language

**Glossary Sheet**:
A sheet in `classes.xlsx` that explains in plain language each term the run uses: one entry per column present and per class value present, and the run's ABC Basis, with none for a Left-out Method. Its text is fixed, reviewed text shipped in the package in both Output Languages, never written by the LLM. A Combined Segmentation's cell, such as BZ, is explained from its two parts ("B in ABC, Z in XYZ"), not with text of its own.
_Avoid_: Legend, data dictionary, key

**Stale Plan**:
A Segmentation Plan whose Data Sources have changed since it was proposed, whether by a Data Update (a file replaced or appended) or by a file changed in place, so it needs Profiling again before the next Segmentation Run.
_Avoid_: Outdated plan, invalid plan

**Class Summary**:
Per-class counts and value shares produced by a Segmentation Run, including grids for Combined Segmentations.
_Avoid_: Dashboard, overview

**Class Policy**:
A recommended way to handle the Items in one class: their Storage Zone, Cycle Count frequency, Pick-Face Replenishment approach, and review of slow and non-moving stock.
_Avoid_: Strategy, rule, playbook

**Storage Zone**:
A band of storage locations ranked by how fast they are to pick from: golden, standard or reserve.
_Avoid_: Slot class, area, aisle

**Pick Face**:
The location an Item is picked from, holding a small amount of stock refilled from reserve. It is fixed when kept for one Item, or dynamic when assigned to an Item only while it needs one.
_Avoid_: Pick location, forward location, pick slot

**Pick-Face Replenishment**:
Moving stock from reserve to an Item's Pick Face so that picks find enough there. It is internal to the warehouse, not the Client buying more stock.
_Avoid_: Restock, top-up, replenishment

**Cycle Count**:
Counting the stock of some Items at their locations on a rolling schedule, rather than counting the whole warehouse at once.
_Avoid_: Stocktake, physical inventory, audit

**Short Pick**:
A pick that finds less stock at the Pick Face than the stock records show.
_Avoid_: Stock-out, mis-pick

**Policy Library**:
The curated default Class Policies that Inventory Lens ships with in the Defaults: one per class, and a rule for putting a Combined Segmentation cell's policy together from the policies of the classes it joins.
_Avoid_: Playbook, rulebook

**Advice**:
Context-specific guidance the LLM adds to a Class Policy, or gives on what to do with the Items of a class, always labelled as Advice and never containing policy numbers. It is saved with a Segmentation Run's Class Policies only when the Analyst asks.
_Avoid_: Insight, recommendation, tip

## Quality

**Synthetic Organization**:
A generated set of Data Sources with known characteristics, plus the Feasibility Verdicts and Segmentation Plan expected for it.
_Avoid_: Fixture, test dataset, sample data

**Persona Sheet**:
A description of a simulated Analyst and their organization, used to answer Interview questions consistently during evaluation.
_Avoid_: Script, character, user profile
