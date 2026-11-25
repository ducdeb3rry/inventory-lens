# New files update a Workspace only on the Analyst's Confirmation, one organization per Workspace

A Workspace holds one organization's work. When the Analyst brings new files to it, the engine measures them against the Data Sources they would replace: whether the columns are the same, how many Clients and Items the two have in common, and how their dates relate. The LLM proposes from those measurements whether the files are a Data Update of this organization's data or another organization's files, which belong in a new Workspace of their own; only the Analyst's Confirmation decides. A confirmed Data Update replaces the Data Source's file and keeps its name, so the Field Mapping, earlier Segmentation Runs and Run Comparisons still refer to it. What the Analyst gave is kept: the Interview, Criticality Rules, Discrepancy resolutions, the VED classes they confirmed, and their own choices in the Segmentation Plan, which are carried over into the next plan drafted and checked again against the new data. What depends on the data is done again: Profiling, the Field Mapping's Confirmation (the earlier Field Mapping is proposed again when every column it uses is still there), VED classes for new Items, the Data Landscape's Confirmation, completing Discovery and the plan's Confirmation. Segmentation Runs are never changed: each keeps its plan, its classes and the fingerprints of the Data Sources it ran on. We chose this because an Analyst's next export is the common case, redoing the Interview for it wastes their time, and mixing two organizations' data in one Workspace would make every result wrong without any error showing it (see ADR-0001: the engine measures, the LLM interprets).

## Considered Options

- Every new export starts a new Workspace: simple and safe, but the Analyst repeats the whole Interview and loses Run Comparisons across exports.
- The LLM decides from the file names or headers: quick, but an export from another organization in the same WMS has the same headers, and the decision would be neither measured nor the Analyst's.
- Measuring a file the Analyst overwrote in place: the engine keeps no copy of a Data Source's content, so the earlier content cannot be measured against. Such a change stays a Stale Plan, handled with a fresh round of Profiling.

## Consequences

- Appending Movements or Stock Snapshots to a Data Source is a Data Update of another kind, to be added beside replacing.
- A Data Source's name outlives its file: `data_updates.yaml` in the Workspace records each file it has read, with the measurements the Analyst confirmed on.
