# The v1 Defaults target the 3PL warehouse operator, not the inventory owner

The first Defaults and Policy Library are built for an Analyst working at a third-party logistics (3PL) distribution center, where the stock belongs to the operator's Clients. That Analyst's goals are operational: slotting, cycle counting, labour and space. They are not the owner's goals of stock levels and replenishment. Inventory segmentation literature usually assumes the owner's perspective, with ABC by consumption value. We deliberately start with the operator because WMS exports almost always contain pick data but often lack unit cost, and because 3PL operators are poorly served by existing tools. The core stays industry-neutral, and other perspectives are added later as overlays on the Defaults.

## Considered Options

- Inventory owner perspective (classic value-based ABC, safety stock policies): the textbook default, but a different user from the one we know.
- Both perspectives in v1: doubles the Defaults and the Policy Library before either is validated.
