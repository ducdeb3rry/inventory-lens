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

**Data Source**:
A file or connection the Analyst points Inventory Lens at, which holds inventory-related data such as item master data or transaction history.
_Avoid_: Dataset, input, feed

**Profiling**:
Inventory Lens inspecting Data Sources directly to infer their structure, content and quality, before asking the Analyst anything.
_Avoid_: Scanning, data audit

**Interview**:
The questions Inventory Lens asks the Analyst about what Profiling cannot infer, such as business objectives, constraints and preferences.
_Avoid_: Questionnaire, survey, chat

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

**Segmentation Plan**:
The editable record of which Segmentation Methods and Combined Segmentations to apply and with which parameters, each with the reasoning behind it. Inventory Lens proposes it from Discovery; the Analyst may change it.
_Avoid_: Settings, configuration, preferences

**Segmentation Run**:
Applying a Segmentation Plan to the data to give each item its class. It happens only when the Analyst explicitly asks for it.
_Avoid_: Analysis, execution, job
