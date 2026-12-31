# Requirements: Metro Evolver (Munich)

## Introduction

Metro Evolver removes Munich's U-Bahn, evolves a new metro network from scratch on the same budget, and compares the two. The simulation runs offline in Python. A static website replays the saved results.

The question the site answers: **given the same money, does evolution reinvent the real U-Bahn or find something different?**

### Glossary

- **Zone**: an H3 resolution-8 hexagon with a population count and an attraction weight.
- **Candidate**: an H3 resolution-9 hexagon centre where a station may be placed.
- **Baseline**: the city with no U-Bahn. The S-Bahn stays.
- **Real network**: the U-Bahn as mapped in OpenStreetMap, snapped to candidates.
- **Champion**: the best evolved network so far.
- **Fast evaluation**: scores a network with car travel times frozen at baseline.
- **Full evaluation**: scores a network with road congestion recalculated.
- **Perceived travel time**: the fitness value, in minutes per trip, defined in design.md section 5.

### Out of scope for this version

Cities other than those in Requirement 11, new roads, trams, buses, user-drawn lines, user accounts, a backend server, machine learning models, train crowding, tunnelling geology and land prices.

## Requirement 1: City data snapshot

**User story:** As the developer, I want one reproducible data snapshot, so that every run uses identical inputs.

1. WHEN the data command runs THE SYSTEM SHALL download OpenStreetMap roads, rail routes, stations, land use and points of interest for the study area, and the Kontur population subset for Germany.
2. WHEN downloads finish THE SYSTEM SHALL write a processed snapshot containing zones, candidates, the road graph, the S-Bahn, the U-Bahn and display layers.
3. THE SYSTEM SHALL record the source URL, download date, licence and SHA-256 checksum of every raw file in a manifest.
4. IF a download fails or returns no features THEN THE SYSTEM SHALL stop with an error naming the source, and SHALL NOT substitute invented data.
5. THE SYSTEM SHALL keep raw downloads out of git and commit only the processed snapshot, at no more than 20 MB.
6. WHEN the snapshot is validated THE SYSTEM SHALL confirm that total population is between 1.2 and 2.5 million, at least 95% of road nodes are in one strongly connected component, and every zone connects to a road node.

## Requirement 2: Road traffic simulator

**User story:** As the developer, I want the traffic model proven against a published answer, so that I can trust it on a real city.

1. THE SYSTEM SHALL compute user-equilibrium road flows, with link times that rise with flow using the BPR formula.
2. WHEN run on the Sioux Falls test network THE SYSTEM SHALL reach a relative gap of 1e-4 or lower.
3. WHEN run on the Sioux Falls test network THE SYSTEM SHALL produce a Beckmann objective within 0.1% of the value calculated from the published best-known flows.
4. WHEN run on the Braess network THE SYSTEM SHALL reproduce the paradox: adding the extra link raises the equilibrium travel time.
5. THE SYSTEM SHALL conserve flow at every node to within 1e-6 of total demand.

## Requirement 3: Travel demand

**User story:** As the developer, I want a plausible and fixed set of trips, so that networks are compared on equal terms.

1. THE SYSTEM SHALL estimate one morning peak hour of trips between zones using a doubly constrained gravity model.
2. THE SYSTEM SHALL match each zone's trip production and attraction totals to within 0.1%.
3. THE SYSTEM SHALL calibrate the gravity decay so that the mean trip distance is within 2% of the configured target.
4. THE SYSTEM SHALL use the same trip table for the baseline, the real network and every evolved network.
5. THE SYSTEM SHALL store every behavioural assumption in one configuration file, marked as an assumption or given a source.

## Requirement 4: Rail and mode choice

**User story:** As a visitor, I want simulated people to choose sensibly between walking, cycling, driving and rail, so that the result means something.

1. THE SYSTEM SHALL calculate rail time as walking, waiting, riding, stopping and transferring time.
2. THE SYSTEM SHALL split each origin-destination flow across walking, cycling, car and rail using a logit model.
3. WHEN no station is within the walking limit of a trip's origin or destination THE SYSTEM SHALL give rail zero share for that trip.
4. WHEN a full evaluation runs THE SYSTEM SHALL repeat mode choice and road assignment until mode shares change by less than 0.001.
5. THE SYSTEM SHALL keep the S-Bahn, unchanged, in every scenario.

## Requirement 5: Budget

**User story:** As a visitor, I want the AI to have the same money as the real planners, so that the comparison is fair.

1. THE SYSTEM SHALL cost every network with the same formula, covering track, stations and train service.
2. THE SYSTEM SHALL set the budget to the calculated cost of the snapped real network.
3. THE SYSTEM SHALL charge for shared track once, and for train service on every line that uses it.
4. THE SYSTEM SHALL NOT accept any evolved network that is over budget or has more lines than the real network.

## Requirement 6: Evolution

**User story:** As the developer, I want evolution to run unattended and survive interruptions, so that it can continue while I travel.

1. THE SYSTEM SHALL evolve a population of networks using mutation, crossover, selection and elitism.
2. THE SYSTEM SHALL NOT use the real U-Bahn's geometry in initialisation, mutation, repair or fitness.
3. WHEN two runs use the same seed, configuration and snapshot THE SYSTEM SHALL produce identical results.
4. WHEN a run is stopped and resumed THE SYSTEM SHALL produce the same result as an uninterrupted run of the same number of generations.
5. THE SYSTEM SHALL never let the champion's fast fitness get worse from one generation to the next.
6. WHEN the champion improves THE SYSTEM SHALL save a snapshot with its generation, fitness and geometry.
7. WHEN 1,500 generations pass without an improvement of at least 0.1% THE SYSTEM SHALL mark the run as finished.

## Requirement 7: Honest comparison

**User story:** As a visitor, I want to know whether a match with reality is meaningful, so that I am not misled.

1. THE SYSTEM SHALL report full-evaluation results for the baseline, the real network and the champion.
2. THE SYSTEM SHALL report how many real stations have an evolved station within 750 m, and the reverse.
3. THE SYSTEM SHALL report the same overlap figures for 200 random networks on the same budget, as a chance level.
4. THE SYSTEM SHALL re-score the real network and champion with each key assumption raised and lowered by 30%, and report how often the ranking changes.
5. THE SYSTEM SHALL generate every number shown on the site from result files, with no hand-written results.

## Requirement 8: Nightly runs

**User story:** As the developer, I want evolution to continue in the cloud, so that my laptop can stay off.

1. THE SYSTEM SHALL run evolution nightly in GitHub Actions for a configurable time, 60 minutes by default.
2. WHEN a nightly run ends normally THE SYSTEM SHALL commit the state and refreshed website data.
3. IF validation fails THEN THE SYSTEM SHALL NOT commit new results.
4. THE SYSTEM SHALL prevent two evolution runs from overlapping.
5. WHILE a run is marked as finished THE SYSTEM SHALL exit without evolving or committing.
6. WHILE checkpoint 2 is not approved, or a blocking issue is open, THE SYSTEM SHALL NOT evolve or commit on a schedule.
7. WHEN the configuration or snapshot changes THE SYSTEM SHALL require a new run folder, and SHALL NOT resume or publish the replaced run.

## Requirement 9: Website

**User story:** As a visitor on a phone, I want to understand the result in ten seconds, so that I keep exploring.

1. WHEN the site opens THE SYSTEM SHALL show the city map with the evolved network and one headline sentence generated from the results.
2. WHEN the visitor switches between Real, Evolved and Both THE SYSTEM SHALL update the map without reloading.
3. WHEN the visitor drags the timeline or presses play THE SYSTEM SHALL show the champion at that generation.
4. THE SYSTEM SHALL show perceived travel time, average trip time, rail share, congested road length and cost for each network.
5. WHEN the visitor taps a station THE SYSTEM SHALL show its lines and the population within 750 m.
6. THE SYSTEM SHALL work from 360 px wide upward, be usable by keyboard, and respect reduced-motion settings.
7. THE SYSTEM SHALL load no more than 5 MB in total for the first view.
8. THE SYSTEM SHALL include a Method page stating the assumptions, limits and data credits, and a visible note that this is an experiment and not planning advice.
9. IF a data file fails to load THEN THE SYSTEM SHALL show a readable message instead of an empty map.

## Requirement 10: GPU scoring (stage 4)

**User story:** As the owner, I want evolution to use my GPU, so that I can search far more networks.

1. WHERE a CUDA GPU is available THE SYSTEM SHALL score a whole population in batches on it when asked.
2. THE SYSTEM SHALL match the CPU fast evaluation within 0.001 minutes per network.
3. THE SYSTEM SHALL score every saved champion again on the CPU, and publish only CPU full evaluation figures.
4. IF the GPU is requested but not usable THEN THE SYSTEM SHALL stop with a clear message and not switch to the CPU silently.
5. THE SYSTEM SHALL keep working, and pass all other tests, on a machine without a GPU.

## Requirement 11: More cities (stage 4)

**User story:** As a visitor, I want to compare cities, so that I can see whether the result holds beyond Munich.

1. THE SYSTEM SHALL support Munich, Berlin and Hamburg through one configuration file per city, with no city-specific code.
2. THE SYSTEM SHALL apply the snapshot checks of Requirement 1 to every city, with a population range set per city.
3. THE SYSTEM SHALL leave Munich's published results unchanged by the move to per-city configuration.
4. WHEN the visitor chooses a city THE SYSTEM SHALL load that city's data and show its own headline, chosen by the rules in Requirement 7.
5. THE SYSTEM SHALL evolve at least 5 seeds per city and show how much their results differ.
6. THE SYSTEM SHALL keep the first view within the limit in Requirement 9.7.
