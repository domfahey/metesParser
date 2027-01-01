# 0015. Draw a curve placed by closure, marked as calculated

- Status: Accepted
- Date: 2027-01-01
- Source: PR for branch `feat/draw-calculated-curve`; extends [ADR 0014](0014-place-a-lone-curve-by-closure-when-both-ends-fit.md)

## Context

ADR 0014 lets verification place a lone curve with no stated bearing. Plots and dashboards did not, so a verified parcel was drawn without that curve and anything after it, and a dashboard reported its geometry as blocked beside passed checks.

## Decision

Plots and dashboards draw the curve exactly when verification places it, through the one rule in `mp_verify.closing_curve`. A curve that is only suggested to the reviewer stays unresolved.

The drawn arc carries `calculated_chord_azimuth_deg`, beside the call's blank bearing and never in place of it. The plot page, dashboard, map evidence and SVG, PDF, DXF and GeoJSON deliveries label it as calculated and not stated in the deed; the plot page and dashboard also draw it dashed.

The field is left out of stored data when unused, so geometry hashes, placements and packages of every other plot stay valid. `PLOT_BUILDER_VERSION` and `CALCULATOR_VERSION` are unchanged for the same reason: raising them would change every stored hash.

## Consequences

- A stored plot or dashboard of a parcel with such a curve no longer matches a fresh calculation and must be prepared again. A placement bound to it needs revalidation.
- A plot request carries calls only, not courses the parser skipped. If a course was skipped and the rest still closes with both ends fitting, the curve is drawn although verification, given the skip, blocks.
- Closure diagnosis, description comparison, corridors and the browser's edit preview still treat the curve as unresolved.
- The in-chat Mapbox preview draws the curve without the label.
