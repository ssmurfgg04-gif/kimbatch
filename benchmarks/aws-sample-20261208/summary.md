# Stratified sample benchmark summary (local T480 run)

- ID-set equality (sample vs parallel results): True (missing=0, extra=0)
- Parallel per-file wall_s: median 1.13, mean 4.191, P90 6.991, P99 73.74, max 97.291, n=100
- Serial per-file seconds (official=last run): median 13.295, mean 15.843, P90 20.332, P99 52.906, max 85.949, n=100
- Serial total: 1584.328s; parallel wall (workers 4): 309.243s; speedup: 5.123
- Status distribution (workers 4): {'sorry': 8, 'ok': 92}
- Recovery count (recovered or attempts>1): 0
- Projection 162,170 x mean(parallel wall_s)/3600 = 188.78 core-hours (tail-dominated; sample cannot resolve extreme tail)

## Spot-check of ok records (seed 20261208; serial exit cross-ref)
- lean/OAI/GroupTheory/PolycyclicRecognition/Analysis/CompactSegmentLimit.lean wall_ms=1167 attempts=1 serial_exit=0 serial_s=10.846
- lean/OAI/AlgebraicGeometry/PELModuli/CMPoints/PointField.lean wall_ms=321 attempts=1 serial_exit=0 serial_s=17.774
- lean/OAI/Probability/LogConcave/OraclePrograms/RoutineKind.lean wall_ms=1487 attempts=1 serial_exit=0 serial_s=17.936
- lean/OAI/AlgebraicGeometry/AbelianModuli/HilbertConstruction/Proper/FiniteSourceCover.lean wall_ms=807 attempts=1 serial_exit=0 serial_s=11.879
- lean/OAI/MathematicalPhysics/Boltzmann/Branching/CompactParameterConvergence.lean wall_ms=5069 attempts=1 serial_exit=0 serial_s=14.311
- lean/OAI/Combinatorics/RamseyFive/Entropy/MessageWeights.lean wall_ms=1316 attempts=1 serial_exit=0 serial_s=17.881
- lean/OAI/Analysis/Pureness/Operators/BoundedProductStarHom.lean wall_ms=1661 attempts=1 serial_exit=0 serial_s=13.052
- lean/OAI/AlgebraicGeometry/CycleClass/Thom/LocalizedCompositeKernel.lean wall_ms=804 attempts=1 serial_exit=0 serial_s=12.272
- lean/OAI/NumberTheory/Ostmann/Characters/HigherBiasSourceTargetsShell.lean wall_ms=6341 attempts=1 serial_exit=0 serial_s=21.599
- lean/OAI/Geometry/RCD/Sobolev/QuadraticEnergyLimit.lean wall_ms=1775 attempts=1 serial_exit=0 serial_s=13.546
