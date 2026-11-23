"""English text of the workbooks, the reference the Vietnamese is written against."""

TEXT: dict[str, str] = {
    "sheet.classes": "Classes",
    "sheet.glossary": "Glossary",
    "glossary.type": "Type",
    "glossary.term": "Term",
    "glossary.meaning": "Meaning",
    "type.column": "Column",
    "type.class": "Class",
    "type.basis": "ABC Basis",

    "column.client": "Client",
    "column.client.meaning": "The company that owns the stock.",
    "column.item_code": "Item code",
    "column.item_code.meaning": "The code that identifies the Item for its Client.",
    "column.site": "Site",
    "column.site.meaning": (
        "The warehouse, distribution center or store where the stock is held. Each row is "
        "one Item at one Site."
    ),
    "column.lifecycle_class": "Lifecycle class",
    "column.lifecycle_class.meaning": (
        "New or Obsolete for an Item whose history is too short or has stopped; empty for "
        "every other Item. Such an Item is kept out of the methods the plan says it is kept "
        "out of, and its cells for those methods are empty."
    ),
    "column.abc_rank": "ABC rank",
    "column.abc_rank.meaning": (
        "The Item's place when Items are sorted by the ABC Basis, largest first. 1 is the "
        "largest."
    ),
    "column.units_picked": "Units picked",
    "column.units_picked.meaning": (
        "Units picked for the Item in the Look-back Window, in its Unit of Measure."
    ),
    "column.hits": "Hits",
    "column.hits.meaning": (
        "Order lines picked for the Item in the Look-back Window, whatever the quantity."
    ),
    "column.cube": "Cube per unit",
    "column.cube.meaning": "The space one unit of the Item takes up, from its dimensions.",
    "column.cube_moved": "Cube moved",
    "column.cube_moved.meaning": "Units picked times the cube per unit.",
    "column.unit_price": "Unit price",
    "column.unit_price.meaning": "The Item's unit price, or its unit cost where no price is given.",
    "column.value": "Value picked",
    "column.value.meaning": "Units picked times the unit price.",
    "column.share": "Share",
    "column.share.meaning": "The Item's share of the total on the ABC Basis.",
    "column.cumulative_share": "Cumulative share",
    "column.cumulative_share.meaning": (
        "The Item's share plus the shares of all Items ranked above it. ABC classes are cut "
        "where this reaches the Cut-offs of the Segmentation Plan."
    ),
    "column.abc_class": "ABC class",
    "column.abc_class.meaning": "The Item's class in ABC: A, B or C.",
    "column.xyz_mean_units_picked": "Mean units picked per period",
    "column.xyz_mean_units_picked.meaning": (
        "The Item's average units picked per Demand Period in the Look-back Window."
    ),
    "column.xyz_cv": "Coefficient of variation",
    "column.xyz_cv.meaning": (
        "How much the Item's demand varies from one Demand Period to the next, relative to "
        "its mean: the standard deviation divided by the mean. The lower, the steadier."
    ),
    "column.xyz_class": "XYZ class",
    "column.xyz_class.meaning": "The Item's class in XYZ: X, Y or Z.",
    "column.ved_source": "VED source",
    "column.ved_source.meaning": (
        "Where the Item's VED class came from: a Criticality Rule, the Analyst's own label, "
        "or a proposal the Analyst confirmed."
    ),
    "column.ved_rule": "VED rule number",
    "column.ved_rule.meaning": (
        "The number of the Criticality Rule that gave the Item its VED class, when the "
        "source is a rule."
    ),
    "column.ved_class": "VED class",
    "column.ved_class.meaning": "The Item's class in VED: V, E or D.",
    "column.fsn_weeks_picked": "Weeks picked",
    "column.fsn_weeks_picked.meaning": (
        "The number of weeks in the Look-back Window in which the Item was picked."
    ),
    "column.fsn_frequency": "Pick frequency",
    "column.fsn_frequency.meaning": (
        "The share of the weeks in the Look-back Window in which the Item was picked."
    ),
    "column.fsn_class": "FSN class",
    "column.fsn_class.meaning": "The Item's class in FSN: F, S or N.",
    "column.hml_unit_price": "Unit price (HML)",
    "column.hml_unit_price.meaning": "The unit price HML classes the Item by.",
    "column.hml_share_priced_above": "Share of Items priced above",
    "column.hml_share_priced_above.meaning": (
        "The share of Items with a unit price that are priced higher than this Item."
    ),
    "column.hml_class": "HML class",
    "column.hml_class.meaning": "The Item's class in HML: H, M or L.",

    "class.ABC.A": "ABC class A",
    "class.ABC.A.meaning": (
        "The Items that account for the largest part of the total on the ABC Basis: the "
        "first ranked, up to the A Cut-off."
    ),
    "class.ABC.B": "ABC class B",
    "class.ABC.B.meaning": "The Items after class A, up to the B Cut-off.",
    "class.ABC.C": "ABC class C",
    "class.ABC.C.meaning": (
        "The remaining Items, which account for the smallest part of the total."
    ),
    "class.XYZ.X": "XYZ class X",
    "class.XYZ.X.meaning": "Items with steady demand: the lowest variation.",
    "class.XYZ.Y": "XYZ class Y",
    "class.XYZ.Y.meaning": "Items with demand that varies moderately.",
    "class.XYZ.Z": "XYZ class Z",
    "class.XYZ.Z.meaning": "Items with the most variable demand.",
    "class.VED.V": "VED class V",
    "class.VED.V.meaning": (
        "Vital: Items whose absence would break the Client's service commitments."
    ),
    "class.VED.E": "VED class E",
    "class.VED.E.meaning": (
        "Essential: Items that matter to the Client's service but whose absence can be "
        "covered for a short time."
    ),
    "class.VED.D": "VED class D",
    "class.VED.D.meaning": "Desirable: Items whose absence does not affect service commitments.",
    "class.FSN.F": "FSN class F",
    "class.FSN.F.meaning": "Fast-moving: Items picked in most weeks of the Look-back Window.",
    "class.FSN.S": "FSN class S",
    "class.FSN.S.meaning": "Slow-moving: Items picked in some, but not most, weeks.",
    "class.FSN.N": "FSN class N",
    "class.FSN.N.meaning": "Non-moving: Items not picked in any week of the Look-back Window.",
    "class.HML.H": "HML class H",
    "class.HML.H.meaning": "High: the Items with the highest unit prices.",
    "class.HML.M": "HML class M",
    "class.HML.M.meaning": "Medium: Items with mid-range unit prices.",
    "class.HML.L": "HML class L",
    "class.HML.L.meaning": (
        "Low: the Items with the lowest unit prices, and Items with no unit price."
    ),
    "class.Lifecycle.New": "Lifecycle class New",
    "class.Lifecycle.New.meaning": (
        "An Item whose history is too short to class it fairly yet."
    ),
    "class.Lifecycle.Obsolete": "Lifecycle class Obsolete",
    "class.Lifecycle.Obsolete.meaning": "An Item that has not been picked for a long time.",

    "combined.column": "{name} combined class",
    "combined.column.meaning": (
        "The Item's class in each method of {name}, one letter per method, in that order."
    ),
    "combined.part": "{class} in {method}",
    "combined.separator": ", ",

    "basis.term": "ABC Basis: {name}",
    "basis.units_picked": "units picked",
    "basis.units_picked.meaning": "ABC ranks Items by their share of all units picked.",
    "basis.hits": "Hits",
    "basis.hits.meaning": (
        "ABC ranks Items by their share of all Hits, the order lines picked whatever the "
        "quantity."
    ),
    "basis.cube_moved": "cube moved",
    "basis.cube_moved.meaning": (
        "ABC ranks Items by their share of all cube moved: units picked times the cube per "
        "unit."
    ),
    "basis.value": "value",
    "basis.value.meaning": (
        "ABC ranks Items by their share of all value picked: units picked times the unit "
        "price."
    ),

    "value.ved_source.rule": "rule",
    "value.ved_source.Analyst label": "Analyst label",
    "value.ved_source.proposal": "proposal",

    "sheet.class_changes": "Class changes",
    "column.change": "Change",
    "column.change.meaning": (
        "Whether the row's class changed between the two Segmentation Runs compared, or the "
        "row is only in the later run, or only in the earlier one."
    ),
    "value.change.changed": "changed",
    "value.change.new": "new in the later run",
    "value.change.gone": "gone from the later run",
    "changes.from": "{column}, earlier run {run}",
    "changes.from.meaning": (
        "{column} in Segmentation Run {run}, the earlier of the two runs compared. Empty "
        "when the row is not in that run or has no class there."
    ),
    "changes.to": "{column}, later run {run}",
    "changes.to.meaning": (
        "{column} in Segmentation Run {run}, the later of the two runs compared. Empty when "
        "the row is not in that run or has no class there."
    ),
}
