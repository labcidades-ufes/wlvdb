# Focused exporter checks use synthetic data and never register an official year.
api <- new.env(parent = globalenv())
sys.source("scripts/export_gloria_panel.R", api)
testthat::test_that("native panel conversion keeps source flows, weighted lambda and qualified rates", {
  n <- data.frame(country = rep(c("BRA", "DYE"), each = 2), sector = rep(c("1", "2"), 2),
    productive = c(1, 0, 1, 1), people_total = c(10, 20, 30, 40), employees = c(5, 10, 15, 20),
    hours_total = c(100, 200, 300, 400), hours_employees = c(50, 100, 150, 200),
    new_value_hours = c(100, 0, 300, 400), value_added = c(50, -2, 70, 80),
    net_value_added_usd = c(45, -3, 60, 75), x = c(100, 300, 200, 200),
    lambda_hours_per_usd = c(2, 4, 3, 5), gross_output_hours = c(200, 1200, 600, 1000),
    compensation_empe = c(20, 30, 40, 50), labour_income_total = c(25, 27, 45, 55),
    mixed_income_net = c(10, -6, 10, 10), operating_surplus_net = c(5, -9, 7, 8),
    employee_reproduction_hours = c(10, 20, 30, 40), all_worker_reproduction_hours = c(12, 19, 32, 44),
    employee_surplus_rate = c(4, NA, 4, 4), all_worker_surplus_rate = c(7, NA, 8, 9),
    cfc = c(5, 1, 10, 5), depreciation_embodied_hours = c(3, 4, 5, 6))
  d <- data.frame(country = rep(c("BRA", "DYE"), each = 2), partner = rep(c("DYE", "BRA"), each = 2),
    sector = rep(c("1", "2"), 2), productive = c(1, 0, 1, 1),
    exports_currency = c(10, 20, 3, 5), embodied_labour = c(20, 80, 9, 25),
    transfer_labour = c(2, 8, 1, 4), transfer_currency = c(1, 2, 3, 4))
  c <- data.frame(country = c("BRA", "DYE"), employee_surplus_rate = c(4, NA), all_worker_surplus_rate = c(7, NA))
  dictionary <- api$wlv_gloria_panel_dictionary("gfcf_positive_cfc")
  v <- api$wlv_gloria_panel_values(n, d, c, dictionary)
  testthat::expect_equal(v$national["gloria_lambda.s.hr_usd", "BRA"], 3.5)
  testthat::expect_equal(v$national["gloria_lambda.s.hr_usd", "DYE"], 4)
  testthat::expect_equal(v$national["surplus_value.emp_p.r.pc", "BRA"], 7)
  testthat::expect_true(is.na(v$national["surplus_value.emp_p.r.pc", "DYE"]))
  testthat::expect_equal(v$sector["gloria_mixed_income_net.s.us", "2", "BRA"], -6)
  testthat::expect_equal(v$national["gdp.s.us", "BRA"], 48)
  testthat::expect_equal(v$national["gdp.p.s.us", "BRA"], 50)
  testthat::expect_equal(v$national["gloria_productive_employees.s.un", "BRA"], 5)
  testthat::expect_equal(v$national["gloria_hours_per_employee_p.m.mv", "BRA"], 10)
  testthat::expect_equal(v$national["gloria_reproduction_per_employee_p.m.mv", "BRA"], 2)
  testthat::expect_equal(v$national["gloria_hours_per_employee_p.m.mv", "DYE"], 10)
  testthat::expect_equal(v$national["gloria_reproduction_per_employee_p.m.mv", "DYE"], 2)
  testthat::expect_true(is.na(v$sector["gloria_hours_per_employee_p.m.mv", "2", "BRA"]))
  testthat::expect_equal(v$national["trade_transfers.p.s.mv", ], c(BRA = -3, DYE = 3))
  testthat::expect_equal(v$national["trade_transfers.p.m.pc", "BRA"], -.03)
  n$employees[2] <- NA
  n$labour_income_total[2] <- NA
  missing <- api$wlv_gloria_panel_values(n, d, c, dictionary)
  testthat::expect_true(is.na(missing$national["empe.s.un", "BRA"]))
  testthat::expect_true(is.na(missing$national["compensation.emp.s.us", "BRA"]))
  testthat::expect_equal(missing$national["hours_worked.emp.s.hr", "BRA"], 300)
  testthat::expect_error(api$wlv_gloria_panel_values(n[-1, ], d, c, dictionary), "Incomplete native")
  n$employees[3] <- 0; n$hours_employees[3] <- 0
  incomplete <- api$wlv_gloria_panel_values(n, d, c, dictionary)
  testthat::expect_true(is.na(incomplete$national["gloria_reproduction_per_employee_p.m.mv", "DYE"]))
  testthat::expect_equal(incomplete$national["gloria_hours_per_employee_p.m.mv", "DYE"], 10)
  n$cfc[1L] <- -5; n$depreciation_embodied_hours[] <- 0
  zero <- api$wlv_gloria_panel_values(n, d, c, api$wlv_gloria_panel_dictionary("zero"))
  testthat::expect_equal(zero$national["capital_depreciation.s.us", "BRA"], -4)
  testthat::expect_equal(zero$sector["capital_depreciation.s.us", "1", "BRA"], -5)
  testthat::expect_true(all(zero$national["gloria_depreciation.s.mv", ] == 0))
})
testthat::test_that("panel commerce excludes only native domestic exact zeros", {
  detail <- data.frame(country = c("BRA", "BRA", "DYE", "DYE"), partner = c("BRA", "DYE", "BRA", "DYE"),
    sector = "1", productive = TRUE, exports_currency = c(0, 2.5, 3.5, 0),
    embodied_labour = c(0, 5, 7, 0), transfer_labour = c(0, -2, 1, 0), transfer_currency = c(0, -1, .5, 0))
  original <- detail
  view <- api$wlv_gloria_panel_international_detail(detail)
  expected <- api$wlv_gloria_panel_detail(detail[c(2L, 3L), ])
  testthat::expect_identical(view$data, expected)
  testthat::expect_identical(detail, original)
  testthat::expect_identical(view$transformation$domestic_zero_rows_excluded, 2L)
  testthat::expect_true(view$transformation$international_values_unchanged)
  detail$transfer_labour[1L] <- 1e-300
  testthat::expect_error(api$wlv_gloria_panel_international_detail(detail), "exact zeros")
  detail$transfer_labour[1L] <- NA_real_
  testthat::expect_error(api$wlv_gloria_panel_international_detail(detail), "exact zeros")
})

testthat::test_that("GLORIA contracts expose modelled employment and do not invent stock", {
  d <- api$wlv_gloria_panel_dictionary()
  testthat::expect_false(any(grepl("capital_stock|profit_rate|capital_fixed", d$code)))
  testthat::expect_identical(d$canonical_unit[d$code == "emp.s.un"], "gloria_modelled_employment_unit")
  testthat::expect_match(d$description_en[d$code == "emp.s.un"], "FTE")
  testthat::expect_identical(d$canonical_unit[d$code == "hours_worked.emp.s.hr"], "hour")
  testthat::expect_identical(d$display_multiplier[d$code == "surplus_value.emp_p.r.pc"], 100)
  testthat::expect_match(d$description_en[d$code == "compensation.emp.s.us"], "alpha B.3n", fixed = TRUE)
})

testthat::test_that("depreciation notes follow the authenticated scenario rather than source CFC", {
  zero <- api$wlv_gloria_panel_dictionary("zero")
  positive <- api$wlv_gloria_panel_dictionary("gfcf_positive_cfc")
  rates <- c("surplus_value.empe_p.r.pc", "surplus_value.emp_p.r.pc")
  testthat::expect_identical(zero$code, positive$code)
  testthat::expect_true(all(grepl("D=0", zero$description_pt[zero$code %in% rates], fixed = TRUE)))
  testthat::expect_match(zero$description_pt[zero$code == "capital_depreciation.s.us"], "sinal original", fixed = TRUE)
  testthat::expect_match(zero$description_pt[zero$code == "gloria_depreciation.s.mv"], "não há alocação", fixed = TRUE)
  testthat::expect_match(positive$description_pt[positive$code == "gloria_depreciation.s.mv"], "incluem essa depreciação modelada", fixed = TRUE)
  testthat::expect_false(any(grepl("capital_stock|profit_rate|capital_fixed", zero$code)))
  testthat::expect_error(api$wlv_gloria_panel_dictionary("signed_cfc"), "Unsupported")
})

testthat::test_that("visible source notes distinguish projected years and authenticate the precision assumption", {
  validation <- list(digits = 5L, cells_checked = 100L, grid_violation_count = 0L,
    all_published_values_on_declared_grid = TRUE)
  accounting <- list(policy = list(source_rounding = list(kind = "significant_digits", digits = 5L,
    zero_policy = "exact_published_zero", assumption = TRUE)),
    source_rounding_validation = list(T = validation, Y = validation, V = validation))
  notes <- api$wlv_gloria_panel_source_notes(list(`1990` = accounting, `2029` = accounting))
  testthat::expect_match(notes$pt, "1990–2023 são estimativas históricas modeladas", fixed = TRUE)
  testthat::expect_match(notes$pt, "2024–2029 são projeções da fonte", fixed = TRUE)
  testthat::expect_match(notes$pt, "5 algarismos significativos", fixed = TRUE)
  testthat::expect_match(notes$pt, "hipótese da execução, não declaração", fixed = TRUE)
  testthat::expect_match(notes$en, "exact published zeros are preserved", fixed = TRUE)
  testthat::expect_identical(notes$precision_by_year[["1990"]], accounting$policy$source_rounding)
  unsupported <- api$wlv_gloria_panel_source_notes(list(`2020` = list()))
  testthat::expect_false(grepl("5 significant digits", unsupported$en, fixed = TRUE))
  accounting$source_rounding_validation$T$all_published_values_on_declared_grid <- FALSE
  testthat::expect_error(api$wlv_gloria_panel_source_notes(list(`1990` = accounting)), "original-text validation")
})

testthat::test_that("rate coverage notes distinguish input availability from economic acceptance", {
  notes <- api$wlv_gloria_panel_coverage_notes()
  testthat::expect_match(notes$pt, "insumos laborais completos não implicam cobertura econômica integral", fixed = TRUE)
  testthat::expect_match(notes$pt, "renda do trabalho não negativa, reprodução positiva", fixed = TRUE)
  testthat::expect_match(notes$pt, "não se substituem por agregados parciais", fixed = TRUE)
  testthat::expect_match(notes$en, "This does not imply missing labour values or trade flows", fixed = TRUE)
})

testthat::test_that("annual rate coverage preserves unavailable world ratios despite complete labour inputs", {
  nodes <- data.frame(productive = c(TRUE, TRUE, TRUE, FALSE),
    employee_surplus_rate = c(1, NA, 2, 3), all_worker_surplus_rate = c(NA, 1, NA, 3),
    people_total = 4, hours_total = 20, employees = 3, hours_employees = 15,
    compensation_empe = 10, labour_income_total = c(12, 15, -1, 3))
  fields <- c("people_total", "hours_total", "employees", "hours_employees", "compensation_empe", "labour_income_total")
  labour_summary <- list(nodes = 4L, complete = stats::setNames(as.list(rep(TRUE, 6L)), fields))
  coverage <- api$wlv_gloria_panel_rate_coverage(nodes, labour_summary,
    list(employee_surplus_rate = NULL, all_worker_surplus_rate = NULL))
  testthat::expect_equal(coverage$labour_input_complete_nodes, 4)
  testthat::expect_equal(coverage$productive_scope_nodes, 3)
  testthat::expect_equal(coverage$employee_rate_available_nodes, 2)
  testthat::expect_equal(coverage$all_worker_rate_available_nodes, 1)
  testthat::expect_true(is.na(coverage$world_employee_surplus_rate_ratio))
  testthat::expect_true(is.na(coverage$world_all_worker_surplus_rate_ratio))
  available <- api$wlv_gloria_panel_rate_coverage(nodes, labour_summary,
    list(employee_surplus_rate = 0.125, all_worker_surplus_rate = -0.25))
  testthat::expect_identical(available$world_employee_surplus_rate_ratio, 0.125)
  testthat::expect_identical(available$world_all_worker_surplus_rate_ratio, -0.25)
  nodes$labour_income_total[1L] <- NA_real_
  labour_summary$complete$labour_income_total <- FALSE
  partial <- api$wlv_gloria_panel_rate_coverage(nodes, labour_summary, list())
  testthat::expect_equal(partial$labour_input_complete_nodes, 3)
  labour_summary$complete$labour_income_total <- TRUE
  testthat::expect_error(api$wlv_gloria_panel_rate_coverage(nodes, labour_summary, list()), "rate coverage inputs")
})

testthat::test_that("RDS trade detail is read only under the declared authenticated lossless receipt", {
  scratch <- file.path(Sys.getenv("WLV_CAMPAIGN_ROOT"), "scratch")
  stopifnot(dir.exists(scratch))
  run <- tempfile("gloria-rds-detail-", tmpdir = scratch); dir.create(run)
  detail <- data.frame(country = c("BRA", "DYE"), partner = c("DYE", "BRA"), sector = c("1", "2"),
    productive = c(1L, 0L), exports_currency = c(1.2345678901234567, -2), embodied_labour = c(0, 3),
    transfer_labour = c(-4, 0), transfer_currency = c(-2, 0), label = c("São Paulo", "Áden"))
  path <- file.path(run, "trade-detail.rds"); saveRDS(detail, path)
  hash <- api$wlv_gloria_panel_sha(path)
  receipt <- list(files = list(`trade-detail.rds` = hash), exact_rds_round_trip = TRUE,
    trade_detail = list(path = "trade-detail.rds", format = "rds", sha256 = hash, exact_round_trip = TRUE))
  recovered <- api$wlv_gloria_panel_read_detail(run, receipt)
  testthat::expect_identical(recovered, api$wlv_gloria_panel_detail(detail))
  testthat::expect_identical(recovered$exports_currency, detail$exports_currency)
  testthat::expect_identical(recovered$label, detail$label)
  inconsistent <- receipt; inconsistent$trade_detail$sha256 <- paste(rep("0", 64), collapse = "")
  testthat::expect_error(api$wlv_gloria_panel_read_detail(run, inconsistent), "inconsistent authenticated")
  legacy <- receipt; legacy$trade_detail$format <- "fst"
  testthat::expect_error(api$wlv_gloria_panel_read_detail(run, legacy), "authenticated RDS")
  escaped <- receipt; escaped$trade_detail$path <- "../trade-detail.rds"
  testthat::expect_error(api$wlv_gloria_panel_read_detail(run, escaped), "authenticated RDS")
  altered <- detail; altered$exports_currency[1L] <- 9; saveRDS(altered, path)
  testthat::expect_error(api$wlv_gloria_panel_read_detail(run, receipt), "hash mismatch")
})

gloria_panel_numerical_fixture <- function(method = "output_scaled_original_posteriori", scaled_native = TRUE) {
  lambda <- c(`BRA :: 1` = .25, `DYE :: 1` = 1.5)
  fingerprint <- api$wlv_gloria_panel_lambda_fingerprint(lambda)
  native <- method == "native_original"
  acceptance <- list(method = method, accepted = TRUE, original_gate_passed = native,
    scaled_native_certificate_passed = if (native) FALSE else scaled_native,
    native_original_certificate_passed = native, forward_error_budget = 1e-8, lambda_fingerprint = fingerprint)
  proof <- if (native) NULL else list(passed = TRUE, forward_error_budget = 1e-8,
    norm = "infinity relative to exact solution of supplied floating-point original A and l",
    relative_to_exact_original_solution_bound = 2.3e-10, componentwise_within_budget = FALSE,
    original_rcond_gate_reclassified = FALSE)
  list(lambda = lambda, receipt = list(year = 1990L, depreciation = "zero", numerical_acceptance = acceptance,
      native_solver_returned = native || scaled_native),
    totals = list(numerical_acceptance = acceptance), certificate = list(schema = "wlv-gloria-numerical-certificate/1",
      year = 1990L, acceptance = acceptance, lambda_fingerprint = fingerprint, original_forward_certificate = proof))
}

testthat::test_that("numerical acceptance keeps original rejection and requires the exact original proof", {
  f <- gloria_panel_numerical_fixture()
  accepted <- function(x) api$wlv_gloria_panel_numerical_acceptance(x$receipt, x$totals, x$certificate, x$lambda)
  valid <- accepted(f)
  testthat::expect_false(valid$acceptance$original_gate_passed)
  testthat::expect_false(valid$acceptance$native_original_certificate_passed)
  testthat::expect_equal(valid$original_exact_bound, 2.3e-10)
  testthat::expect_false(valid$original_componentwise_candidate_budget_passed)
  lu <- accepted(gloria_panel_numerical_fixture(scaled_native = FALSE))
  testthat::expect_false(lu$acceptance$scaled_native_certificate_passed)
  native <- accepted(gloria_panel_numerical_fixture("native_original"))
  testthat::expect_true(native$acceptance$original_gate_passed)
  testthat::expect_true(is.na(native$original_exact_bound))
  bad <- f; bad$certificate$original_forward_certificate$relative_to_exact_original_solution_bound <- 2e-8
  testthat::expect_error(accepted(bad), "guarded original")
  bad <- f; bad$certificate$original_forward_certificate$norm <- "weighted scaled norm"
  testthat::expect_error(accepted(bad), "guarded original")
  bad <- f; bad$certificate$original_forward_certificate$passed <- FALSE
  testthat::expect_error(accepted(bad), "guarded original")
  bad <- f; bad$certificate$original_forward_certificate$original_rcond_gate_reclassified <- TRUE
  testthat::expect_error(accepted(bad), "must remain rejected")
  bad <- f; bad$lambda[1L] <- .5
  testthat::expect_error(accepted(bad), "persisted original lambda")
  bad <- f; bad$totals$numerical_acceptance$original_gate_passed <- TRUE
  testthat::expect_error(accepted(bad), "inconsistent numerical")
  bad <- gloria_panel_numerical_fixture(scaled_native = FALSE); bad$receipt$native_solver_returned <- TRUE
  testthat::expect_error(accepted(bad), "Native solver return flag")
  notes <- api$wlv_gloria_panel_numerical_notes(list(`1990` = lu$acceptance))
  testthat::expect_match(notes$pt, "0 desses anos também passaram", fixed = TRUE)
  testthat::expect_match(notes$pt, "gate nativo original permanece reprovado", fixed = TRUE)
  testthat::expect_match(notes$pt, "não garante erro por componente", fixed = TRUE)
})

testthat::test_that("persisted original numerical artifacts are authenticated before panel consumption", {
  f <- gloria_panel_numerical_fixture(); scratch <- file.path(Sys.getenv("WLV_CAMPAIGN_ROOT"), "scratch")
  run <- tempfile("gloria-original-cert-", tmpdir = scratch); dir.create(run)
  jsonlite::write_json(f$certificate, file.path(run, "numerical-certificate.json"), auto_unbox = TRUE, digits = 17)
  saveRDS(list(lambda = f$lambda), file.path(run, "native-solution.rds"))
  files <- c("numerical-certificate.json", "native-solution.rds")
  f$receipt$files <- stats::setNames(lapply(files, function(name) api$wlv_gloria_panel_sha(file.path(run, name))), files)
  f$receipt$numerical_acceptance$original_certificate <- list(path = files[1L], sha256 = f$receipt$files[[files[1L]]])
  f$totals$numerical_acceptance <- f$receipt$numerical_acceptance
  nodes <- data.frame(country = c("BRA", "DYE"), sector = c("1", "1"), lambda_hours_per_usd = as.numeric(f$lambda))
  value <- api$wlv_gloria_panel_read_numerical(run, f$receipt, f$totals, nodes)
  testthat::expect_equal(value$original_exact_bound, 2.3e-10)
  testthat::expect_identical(value$sha256, f$receipt$files[[files[1L]]])
  nodes$lambda_hours_per_usd[1L] <- .5
  testthat::expect_error(api$wlv_gloria_panel_read_numerical(run, f$receipt, f$totals, nodes), "node lambda differ")
  saveRDS(list(lambda = f$lambda * 2), file.path(run, "native-solution.rds"))
  testthat::expect_error(api$wlv_gloria_panel_read_numerical(run, f$receipt, f$totals, nodes), "hash mismatch")
})

testthat::test_that("structural reconstruction stays exact and bound to the recertified vector", {
  f <- gloria_panel_numerical_fixture(scaled_native = FALSE)
  structural <- list(identity = "Original A[,j] exactly zero implies original lambda_j=l_j",
    input_columns_exactly_zero = 1L, changed_components = 1L, tolerance_used = FALSE,
    changed_coordinates = list(list(label = "BRA :: 1", before = -1e-300, after = .25, direct = .25)))
  f$certificate$structural_zero_reconstruction <- structural
  accepted <- function(x) api$wlv_gloria_panel_numerical_acceptance(x$receipt, x$totals, x$certificate, x$lambda)
  testthat::expect_identical(accepted(f)$structural_zero_reconstruction, structural)
  empty <- structural; empty$changed_components <- 0L; empty$changed_coordinates <- list()
  testthat::expect_identical(api$wlv_gloria_panel_structural_reconstruction(list(structural_zero_reconstruction = empty), f$lambda), empty)
  bad <- f; bad$certificate$structural_zero_reconstruction$tolerance_used <- TRUE
  testthat::expect_error(accepted(bad), "structural-zero reconstruction envelope")
  bad <- f; bad$certificate$structural_zero_reconstruction$changed_components <- 2L
  testthat::expect_error(accepted(bad), "structural-zero reconstruction envelope")
  bad <- f; bad$certificate$structural_zero_reconstruction$changed_coordinates[[1L]]$direct <- 0
  testthat::expect_error(accepted(bad), "recertified lambda")
  bad <- f; bad$certificate$structural_zero_reconstruction$changed_coordinates[[1L]]$label <- "UNKNOWN"
  testthat::expect_error(accepted(bad), "recertified lambda")
  bad <- f; bad$certificate$original_forward_certificate$passed <- FALSE
  testthat::expect_error(accepted(bad), "guarded original")
  bad <- gloria_panel_numerical_fixture("native_original"); bad$certificate$structural_zero_reconstruction <- structural
  testthat::expect_error(accepted(bad), "original approval")
})

gloria_panel_labour_fixture <- function(year = 1990L) {
  policies <- list(employee_hours_policy = "proportional", mixed_income_labour_share = "0.5",
    operational_source_employment = "fte_proxy", population_assumption = "Explicit modelled FTE proxy", hours_scope = "modelled_annual_hours")
  h <- list(schema = "wlv-gloria-hours-assumptions/1", year = year, scenario = "fte_standard",
    operational_source_employment = "fte_proxy", population_assumption = policies$population_assumption,
    hours_scope = "modelled_annual_hours", hours_per_source_employment_unit = 2080,
    parameters = list(annual_hours = 2080, fallback_employee_share = .75, mixed_income_labour_share = .5),
    summary = list(share_levels = list(country_observed_section_same_survey_ratio = 2L, explicit_fallback_parameter = 4L)),
    policies = list(standard_weekly_hours = 40, standard_weeks_per_year = 52,
      temporal_policy = "Same-year sources only", employee_share_hierarchy = as.list(c(
        "country_observed_section_same_survey_ratio", "country_observed_macro_same_survey_ratio",
        "country_observed_national_same_survey_ratio", "country_ILO_modelled_national_ratio",
        "global_observed_section_pooled_counts", "global_ILO_modelled_national_pooled_counts",
        "global_observed_national_pooled_counts", "explicit_fallback_parameter"))),
    row_provenance = list(huge = "Must never be copied into the panel summary"), evidence_registry = list(huge = "Omitted"))
  metadata <- list(schema = "wlv-gloria-labour/1", year = year, source = "GLORIA", version = "060",
    currency = "USD", hours_unit = "hour", people_unit = "gloria_modelled_employment_unit",
    employment_population = "modelled_GLORIA_employment_unspecified_status", policies = policies,
    summary = list(nodes = 6L, complete = list(hours_total = TRUE)), hours_assumptions = h,
    inputs = list(`nodes.csv` = list(sha256 = paste(rep("a", 64), collapse = ""))),
    row_provenance = list(huge = "Omitted"))
  list(metadata = metadata, totals = list(labour_policies = policies),
    receipt = list(year = year, inputs = list(`nodes.csv` = metadata$inputs[["nodes.csv"]]$sha256)))
}

testthat::test_that("labour summaries authenticate annual policies without copying row metadata", {
  f <- gloria_panel_labour_fixture()
  summary <- api$wlv_gloria_panel_labour_summary(f$metadata, f$totals, f$receipt)
  testthat::expect_identical(summary$fallback_nodes, 4L)
  testthat::expect_false(any(c("row_provenance", "evidence_registry") %in% names(summary)))
  notes <- api$wlv_gloria_panel_labour_notes(list(`1990` = summary))
  testthat::expect_match(notes$pt, "2.080 h = 40 × 52", fixed = TRUE)
  testthat::expect_match(notes$pt, "D.1 + 0,5 × rendimento misto", fixed = TRUE)
  testthat::expect_match(notes$pt, "H_E = p × H", fixed = TRUE)
  testthat::expect_match(notes$pt, "mesmo ano", fixed = TRUE)
  testthat::expect_match(notes$pt, "p = 0,75", fixed = TRUE)
  testthat::expect_match(notes$pt, "1990: 4/6", fixed = TRUE)
  testthat::expect_match(notes$en, "assumed, not observed", fixed = TRUE)
  operational <- f; operational$metadata$hours_assumptions$summary$share_levels <- list(country_observed_section = 2L, global_observed_pooled_sections = 4L)
  observed <- api$wlv_gloria_panel_labour_summary(operational$metadata, operational$totals, operational$receipt)
  testthat::expect_identical(observed$employee_share_levels, operational$metadata$hours_assumptions$summary$share_levels)
  testthat::expect_identical(observed$fallback_nodes, 0L)
  bad <- f; bad$metadata$hours_assumptions$summary$share_levels$explicit_fallback_parameter <- 7L
  testthat::expect_error(api$wlv_gloria_panel_labour_summary(bad$metadata, bad$totals, bad$receipt), "hierarchy coverage")
  bad <- f; bad$totals$labour_policies$mixed_income_labour_share <- "1"
  testthat::expect_error(api$wlv_gloria_panel_labour_summary(bad$metadata, bad$totals, bad$receipt), "certified annual")
  bad <- f; bad$metadata$hours_assumptions$population_assumption <- "Different population"
  testthat::expect_error(api$wlv_gloria_panel_labour_summary(bad$metadata, bad$totals, bad$receipt), "population assumptions")
  bad_summary <- summary; bad_summary$standard_weeks_per_year <- 51
  testthat::expect_error(api$wlv_gloria_panel_labour_notes(list(`1990` = bad_summary)), "weekly basis")
  changed <- summary; changed$parameters$annual_hours <- 1760
  varied <- api$wlv_gloria_panel_labour_notes(list(`1990` = summary, `1991` = changed))
  testthat::expect_match(varied$pt, "variam por ano", fixed = TRUE)
  testthat::expect_false(grepl("2.080", varied$pt, fixed = TRUE))
})

testthat::test_that("explicit labour paths and both hashes are required before reading assumptions", {
  f <- gloria_panel_labour_fixture(); scratch <- file.path(Sys.getenv("WLV_CAMPAIGN_ROOT"), "scratch")
  run <- tempfile("gloria-labour-receipt-", tmpdir = scratch); dir.create(run)
  path <- file.path(run, "labour.csv"); writeLines("country,sector,hours_total", path)
  f$receipt$labour_path <- normalizePath(path, winslash = "/")
  f$receipt$labour_sha256 <- api$wlv_gloria_panel_sha(path)
  f$metadata$files <- list(`labour.csv` = list(sha256 = f$receipt$labour_sha256))
  metadata_path <- file.path(run, "labour.metadata.json")
  jsonlite::write_json(f$metadata, metadata_path, auto_unbox = TRUE, digits = 17)
  f$receipt$labour_metadata_path <- normalizePath(metadata_path, winslash = "/")
  f$receipt$labour_metadata_sha256 <- api$wlv_gloria_panel_sha(metadata_path)
  recovered <- api$wlv_gloria_panel_read_labour(f$receipt, f$totals, campaign = Sys.getenv("WLV_CAMPAIGN_ROOT"))
  testthat::expect_equal(recovered$summary$fallback_nodes, 4)
  testthat::expect_false("row_provenance" %in% names(recovered))
  bad <- f$receipt; bad$labour_path <- NULL
  testthat::expect_error(api$wlv_gloria_panel_read_labour(bad, f$totals), "explicit authenticated")
  bad <- f$receipt; bad$labour_sha256 <- paste(rep("0", 64), collapse = "")
  testthat::expect_error(api$wlv_gloria_panel_read_labour(bad, f$totals), "hash mismatch")
  writeLines("Altered", metadata_path)
  testthat::expect_error(api$wlv_gloria_panel_read_labour(f$receipt, f$totals), "hash mismatch")
})

testthat::test_that("panel source CSV uses the approved exact decimal reader for all native values", {
  path <- tempfile("gloria-panel-lexemes-", tmpdir = file.path(Sys.getenv("WLV_CAMPAIGN_ROOT"), "scratch"), fileext = ".csv")
  writeLines(c("country,sector,people,cfc,hours,missing,flag,label",
    "BGD,101,415111.5477559469,-0.089816,1.93208400245825e-08,,TRUE,São Paulo",
    "ARE,63,0,0,0,,FALSE,Áden"), path, useBytes = TRUE)
  value <- api$wlv_gloria_panel_csv(path)
  testthat::expect_identical(value$people[1L], 0x1.9561e30e6ef59p+18)
  testthat::expect_identical(value$cfc[1L], -0x1.6fe2e6ea85447p-4)
  testthat::expect_identical(value$sector, c("101", "63"))
  testthat::expect_identical(value$label, c("São Paulo", "Áden"))
  testthat::expect_identical(value$flag, c(TRUE, FALSE))
  testthat::expect_true(all(is.na(value$missing)))
  testthat::expect_true(api$wlv_gloria_panel_write_csv(value, path))
  testthat::expect_identical(api$wlv_gloria_panel_csv(path), value)
})
