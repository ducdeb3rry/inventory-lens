# Inventory Lens

An AI consultant that works out what inventory data an organization has, what it wants from that data, and which inventory segmentation approaches are feasible and suitable for it.

## People

**Analyst**:
The person using Inventory Lens: a supply-chain, inventory or finance practitioner who knows the business domain but is not expected to know statistics or data science.
_Avoid_: User, customer, operator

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

**Canonical Model**:
The fixed shape every Data Source is mapped into: an Item Master, Movements, and optional Stock Snapshots and Locations.
_Avoid_: Schema, data model, standard format

**Item Master**:
The list of Items with their descriptive attributes, such as code, description, category and unit cost.
_Avoid_: Product master, material master, catalogue

**Movement**:
One recorded quantity of an Item entering or leaving stock on a date, such as an issue, receipt or sale.
_Avoid_: Transaction, event, line

**Stock Snapshot**:
The quantity of an Item on hand at a location on a given date.
_Avoid_: Inventory level, balance, on-hand report

**Field Mapping**:
Which column of which Data Source supplies each field of the Canonical Model. Inventory Lens proposes it and the Analyst confirms it.
_Avoid_: Column mapping, schema mapping

**Profiling**:
Inventory Lens inspecting Data Sources directly to infer their structure, content and quality, before asking the Analyst anything.
_Avoid_: Scanning, data audit

**Target KPI**:
An inventory performance measure the Analyst cares about, such as turnover or fill rate, captured in the Interview to shape the Segmentation Plan. Inventory Lens does not compute it.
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
The Analyst explicitly agreeing, or correcting, what Inventory Lens has inferred about their data and situation.
_Avoid_: Validation, approval, sign-off

**Data Landscape**:
Inventory Lens's confirmed understanding of what data an organization has, how it is structured, and how complete and reliable it is.
_Avoid_: Data inventory, data map, schema

**Discovery Report**:
The deliverable of Discovery: the Data Landscape, an assessment of data quality, which Segmentation Methods are feasible, and which are recommended.
_Avoid_: Assessment report, findings, summary

## Segmentation

**Item**:
A distinct stocked product, identified by its item code across all locations.
_Avoid_: SKU, product, material, part

**Stocking Point**:
An Item held at one specific location, such as a warehouse or store.
_Avoid_: SKU-location, item-location, node

**Segmentation Level**:
Whether a Segmentation Run classes Items or Stocking Points. It is chosen in the Segmentation Plan, with Item as the default.
_Avoid_: Granularity, grain

**Method Requirements**:
The data a Segmentation Method needs in order to be applied, such as required fields and minimum history.
_Avoid_: Prerequisites, preconditions

**Feasibility Verdict**:
Whether the Data Landscape meets a Segmentation Method's Method Requirements: Feasible, Feasible with Caveats, or Infeasible with a stated reason. The Analyst may override an Infeasible verdict, and the override is recorded in the Segmentation Plan.
_Avoid_: Eligibility, readiness score

**Segmentation Method**:
A rule for sorting items into classes along one dimension. The supported methods are ABC, XYZ, VED, FSN and HML.
_Avoid_: Technique, algorithm, model

**ABC**:
A Segmentation Method that classes items by their share of total consumption value.

**XYZ**:
A Segmentation Method that classes items by how variable their demand is.

**VED**:
A Segmentation Method that classes items as Vital, Essential or Desirable by how critical they are to operations.

**Criticality Rule**:
A rule, captured in the Interview, that gives a VED class to every item matching a condition (for example, "all Safety items are Vital").

**FSN**:
A Segmentation Method that classes items as Fast-, Slow- or Non-moving by how often they move.

**HML**:
A Segmentation Method that classes items as High, Medium or Low by unit price.

**Combined Segmentation**:
Two or more Segmentation Methods applied together so that each item gets a joint class, such as ABC-XYZ's "AX".
_Avoid_: Matrix, cross-classification, multi-criteria segmentation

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

**Segmentation Run**:
Applying a Segmentation Plan to the data to give each item its class. It happens only when the Analyst explicitly asks for it. Every Segmentation Run is kept, together with the plan it used and a fingerprint of the Data Sources.
_Avoid_: Analysis, execution, job

**Stale Plan**:
A Segmentation Plan whose Data Sources have changed since it was proposed, so it needs Profiling again before the next Segmentation Run.
_Avoid_: Outdated plan, invalid plan

**Class Summary**:
Per-class counts and value shares produced by a Segmentation Run, including grids for Combined Segmentations.
_Avoid_: Dashboard, overview

**Class Policy**:
A recommended way to manage the Items in one class, such as how often to review them and how much safety stock to hold.
_Avoid_: Strategy, rule, playbook

**Policy Library**:
The curated default Class Policies that Inventory Lens ships with, one per class or Combined Segmentation cell.
_Avoid_: Playbook, rulebook

**Advice**:
Context-specific guidance the LLM adds to a Class Policy, always labelled as Advice and never containing policy numbers.
_Avoid_: Insight, recommendation, tip

## Quality

**Synthetic Organization**:
A generated set of Data Sources with known characteristics, plus the Feasibility Verdicts and Segmentation Plan expected for it.
_Avoid_: Fixture, test dataset, sample data

**Persona Sheet**:
A description of a simulated Analyst and their organization, used to answer Interview questions consistently during evaluation.
_Avoid_: Script, character, user profile
