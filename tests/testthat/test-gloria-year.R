gloria_test_root <- if (exists("wlv_test_root")) wlv_test_root else getwd()
if (!file.exists(file.path(gloria_test_root, "scripts/lib/gloria_calculation.R")))
  gloria_test_root <- normalizePath(file.path(gloria_test_root, "../.."), winslash = "/")
gloria <- new.env(parent = baseenv())
sys.source(file.path(gloria_test_root, "scripts/lib/gloria_calculation.R"), gloria)
sys.source(file.path(gloria_test_root, "scripts/lib/gloria_solver.R"), gloria)
sys.source(file.path(gloria_test_root, "scripts/lib/eora_schur_certificate.R"), gloria)
gloria_engine <- new.env(parent = baseenv())
sys.source(file.path(gloria_test_root, "scripts/run_eora_year.R"), gloria_engine)
gloria_bootstrap <- new.env(parent = baseenv())
sys.source(file.path(gloria_test_root, "scripts/runtime_bootstrap.R"), gloria_bootstrap)
gloria_runtime <- as.list(gloria_bootstrap$wlv_load_runtime(gloria_test_root))
gloria_runtime$wlv_eora_schur_certificate <- gloria$wlv_eora_schur_certificate

gloria_runner <- new.env(parent = baseenv())
sys.source(file.path(gloria_test_root, "scripts/run_gloria_year.R"), gloria_runner)

gloria_fixture <- function() {
  Z <- matrix(c(20, 10, 20, 30), 2L)
  demands <- expand.grid(category = c("household", "npish", "government", "gfcf", "inventories", "valuables"),
    country = c("BRA", "USA"), stringsAsFactors = FALSE)
  Y <- matrix(0, 2L, 12L)
  Y[, c(1L, 4L, 7L, 10L)] <- matrix(c(20, 10, 10, 20, 30, 40, 20, 30), 2L)
  nodes <- data.frame(country = c("BRA", "USA"), sector = "S1",
    x = rowSums(Z) + rowSums(Y), people = c(10, 20), productive_strict = 1L,
    productive_broad = 1L, compensation_empe = c(20, 40), cfc = c(5, 10),
    operating_surplus_net = c(30, 60), mixed_income_net = c(10, 15), value_added = c(70, 120))
  labour <- data.frame(country = nodes$country, sector = nodes$sector,
    people_total = nodes$people, hours_total = c(1000, 1800), employees = c(8, 16),
    hours_employees = c(800, 1440), compensation_empe = nodes$compensation_empe,
    labour_income_total = c(25, 50), labour_status = "ilo_imputed")
  metadata <- list(schema = "wlv-gloria-prepared/1", source = "GLORIA", version = "060",
    year = 2010L, currency = "USD", binary = list(dtype = "float64", endian = "little", order = "column-major"),
    accounting = list(passed = TRUE))
  list(nodes = nodes, demands = demands, Z = Z, Y = Y, labour = labour,
    metadata = metadata, runtime = gloria_runtime, engine = gloria_engine)
}

testthat::test_that("native GLORIA solution adds annual CFC and conserves user flows", {
  f <- gloria_fixture(); d <- do.call(gloria$wlv_gloria_calculate, f)
  zero <- do.call(gloria$wlv_gloria_calculate, c(f, list(depreciation = "zero")))
  G <- f$Y[, f$demands$category == "gfcf", drop = FALSE]
  weights <- sweep(G, 2L, colSums(G), "/")
  D <- sweep(weights, 2L, f$nodes$cfc, "*")
  expected <- as.numeric(solve(t(diag(2) - sweep(f$Z + D, 2L, f$nodes$x, "/")),
    f$labour$hours_total / f$nodes$x))
  testthat::expect_equal(d$nodes$lambda_hours_per_usd, expected, tolerance = 1e-12)
  testthat::expect_true(all(d$nodes$lambda_hours_per_usd > zero$nodes$lambda_hours_per_usd))
  testthat::expect_equal(d$nodes$cfc_allocated_usd, f$nodes$cfc, tolerance = 1e-12)
  testthat::expect_equal(d$totals$cfc_allocated_total_usd, 15)
  testthat::expect_equal(zero$totals$cfc_source_total_usd, 15)
  testthat::expect_equal(zero$totals$cfc_allocated_total_usd, 0)
  testthat::expect_true(d$totals$numerical_policy_unchanged)
  testthat::expect_equal(sum(d$countries$transfers_productive_values_net), 0, tolerance = 1e-12)
  testthat::expect_equal(d$baskets$basket_hours_per_usd[1],
    sum(expected * f$Y[, 1L]) / sum(f$Y[, 1L]), tolerance = 1e-12)
  testthat::expect_true(all(is.na(d$nodes$capital_stock_usd)))
  testthat::expect_true(all(is.na(d$nodes$profit_rate)))
  testthat::expect_false(d$totals$capital_stock_available)
})

testthat::test_that("net operating surplus and mixed income never lose CFC twice", {
  f <- gloria_fixture(); a <- do.call(gloria$wlv_gloria_calculate, f)
  f$nodes$cfc <- f$nodes$cfc * 2
  b <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_identical(a$nodes$net_surplus_mixed_usd, b$nodes$net_surplus_mixed_usd)
  testthat::expect_equal(a$nodes$net_surplus_mixed_usd, c(40, 75))
  testthat::expect_equal(a$nodes$net_value_added_usd, c(65, 110))
})

testthat::test_that("productive restriction follows full CFC allocation and source demand stays signed", {
  f <- gloria_fixture(); f$nodes$productive_strict[2L] <- 0L
  a <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_equal(a$totals$cfc_allocated_total_usd, 15)
  testthat::expect_equal(a$totals$cfc_active_users_usd, 5)
  testthat::expect_equal(a$totals$productive_depreciation_flow_usd, 5 / 3)
  testthat::expect_equal(a$totals$productive_user_cfc_excluded_supplier_usd, 10 / 3)
  testthat::expect_equal(a$nodes$lambda_hours_per_usd[2L], 0)
  f <- gloria_fixture(); f$Y[1L, 4L] <- -5
  before <- f$Y; a <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_identical(f$Y, before)
  testthat::expect_equal(a$capital_profile$excluded_disposals_usd[1L], 5)
  testthat::expect_equal(a$nodes$cfc_allocated_usd, c(5, 10))
  f$Y[, 4L] <- 0
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "no positive GFCF")
  testthat::expect_no_error(do.call(gloria$wlv_gloria_calculate, c(f, list(depreciation = "zero"))))
})

testthat::test_that("rates require complete population-compatible coverage and aggregate their operands", {
  f <- gloria_fixture(); a <- do.call(gloria$wlv_gloria_calculate, f)
  basket <- a$baskets$basket_hours_per_usd
  testthat::expect_equal(a$totals$employee_surplus_rate,
    sum(f$labour$hours_employees) / sum(f$labour$compensation_empe * basket) - 1)
  testthat::expect_equal(a$totals$all_worker_surplus_rate,
    sum(f$labour$hours_total) / sum(f$labour$labour_income_total * basket) - 1)
  f$labour$hours_employees[2L] <- NA_real_
  f$labour$labour_income_total[2L] <- NA_real_
  b <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_true(is.na(b$totals$employee_surplus_rate))
  testthat::expect_true(is.na(b$totals$all_worker_surplus_rate))
  testthat::expect_true(is.finite(b$countries$employee_surplus_rate[1L]))
  testthat::expect_true(is.na(b$countries$employee_surplus_rate[2L]))
  testthat::expect_identical(b$income_coverage$status[b$income_coverage$country == "WORLD"],
    c("incomplete_coverage", "incomplete_coverage"))
  r <- gloria$wlv_gloria_income_rate(0, 0, 1, 0, TRUE)
  testthat::expect_true(r$coverage_complete)
  testthat::expect_true(is.na(r$rate))
  testthat::expect_identical(r$status, "nonpositive_reproduction")
  f <- gloria_fixture(); f$labour$labour_income_total[2L] <- -10
  signed <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_equal(signed$nodes$labour_income_total[2L], -10)
  testthat::expect_true(is.na(signed$totals$all_worker_surplus_rate))
})

testthat::test_that("frozen source vectors, keys, hours and native convergence gates are enforced", {
  f <- gloria_fixture(); f$labour <- f$labour[2:1, ]
  testthat::expect_no_error(do.call(gloria$wlv_gloria_calculate, f))
  f <- gloria_fixture(); f$labour$people_total[1L] <- 11
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "frozen GLORIA")
  f <- gloria_fixture(); f$labour$compensation_empe[1L] <- 21
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "frozen GLORIA")
  f <- gloria_fixture(); f$labour <- f$labour[c(1L, 1L), ]
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "exactly once")
  f <- gloria_fixture(); f$labour$hours_total[1L] <- NA_real_
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "Missing productive hours")
  f <- gloria_fixture(); f$metadata$binary$order <- "row-major"
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "binary representation")
  f <- gloria_fixture(); f$Z <- diag(f$nodes$x * 2)
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "Leontief")
})

testthat::test_that("real-year preconditions identify unsupported source coordinates without changing signs", {
  f <- gloria_fixture(); f$nodes$cfc[1L] <- -1
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f),
    "negative source CFC.*BRA :: S1")
  f <- gloria_fixture(); f$nodes$x[2L] <- -1
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f),
    "negative source gross output.*USA :: S1")
  f <- gloria_fixture(); f$Z[1L, 2L] <- -10; before <- f$Z
  a <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_identical(f$Z, before)
  testthat::expect_identical(a$diagnostics$certificate_type, "absolute_convergence_signed")
  testthat::expect_true(all(is.finite(a$nodes$lambda_hours_per_usd)))
  f <- gloria_fixture(); f$Y[1L, 1L] <- -1; before <- f$Y
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "Signed HFCE")
  testthat::expect_identical(f$Y, before)

  f <- gloria_fixture()
  f$Z <- rbind(cbind(f$Z, 0), 0); f$Y <- rbind(f$Y, 0)
  empty <- f$nodes[1L, , drop = FALSE]; empty$sector <- "S0"
  empty[, c("x", "people", "compensation_empe", "cfc", "operating_surplus_net",
    "mixed_income_net", "value_added")] <- 0
  f$nodes <- rbind(f$nodes, empty)
  empty_labour <- f$labour[1L, , drop = FALSE]; empty_labour$sector <- "S0"
  empty_labour[, c("people_total", "hours_total", "employees", "hours_employees",
    "compensation_empe", "labour_income_total")] <- 0
  f$labour <- rbind(f$labour, empty_labour)
  a <- do.call(gloria$wlv_gloria_calculate, f)
  testthat::expect_equal(a$nodes$lambda_hours_per_usd[3L], 0)
  testthat::expect_false(a$nodes$active[3L])
  testthat::expect_equal(a$totals$active_nodes, 2)
  f$Z[1L, 3L] <- 1
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f),
    "zero-output coordinate.*BRA :: S0")
  f$Z[1L, 3L] <- 0; f$labour$hours_total[3L] <- 1
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f),
    "zero-output coordinate.*BRA :: S0")
})

testthat::test_that("D=0 preserves materially negative reported CFC without entering values or rates", {
  f <- gloria_fixture()
  reference <- do.call(gloria$wlv_gloria_calculate, c(f, list(depreciation = "zero")))
  # Actual magnitudes from the source: RUS education 2010 and BRA services 1990.
  f$nodes$cfc <- c(-4716900000, -12896000000)
  before <- f$nodes$cfc
  zero <- do.call(gloria$wlv_gloria_calculate, c(f, list(depreciation = "zero")))
  testthat::expect_identical(zero$nodes$cfc, before)
  testthat::expect_identical(zero$nodes$lambda_hours_per_usd, reference$nodes$lambda_hours_per_usd)
  testthat::expect_identical(zero$totals$employee_surplus_rate, reference$totals$employee_surplus_rate)
  testthat::expect_identical(zero$totals$all_worker_surplus_rate, reference$totals$all_worker_surplus_rate)
  testthat::expect_identical(zero$nodes$net_surplus_mixed_usd, reference$nodes$net_surplus_mixed_usd)
  testthat::expect_equal(zero$nodes$net_value_added_usd, f$nodes$value_added - before)
  testthat::expect_equal(zero$nodes$cfc_allocated_usd, c(0, 0))
  testthat::expect_equal(zero$nodes$depreciation_embodied_hours, c(0, 0))
  testthat::expect_equal(zero$totals$source_cfc$negative_count, 2)
  testthat::expect_true(zero$totals$source_cfc$signs_preserved)
  testthat::expect_equal(zero$totals$source_cfc$negative_total_usd, sum(before))
  testthat::expect_true(zero$totals$cfc_used$zero_flow)
  testthat::expect_false(zero$totals$cfc_used$source_account_used)
  testthat::expect_equal(zero$totals$cfc_used$total_usd, 0)
  testthat::expect_true(all(zero$capital_profile$profile_use == "not_used_zero_depreciation"))
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, f), "negative source CFC")
  f$nodes$cfc[1L] <- NA_real_
  testthat::expect_error(do.call(gloria$wlv_gloria_calculate, c(f, list(depreciation = "zero"))),
    "Unavailable source CFC")
})

testthat::test_that("output scaling certifies original lambda and preserves failed original gate", {
  x <- c(1e-6, 1e6); labels <- c("BRA :: S1", "USA :: S1")
  B <- matrix(c(0.2, 0.05, 0.15, 0.1), 2L)
  flows <- sweep(B, 1L, x, "*")
  A <- sweep(flows, 2L, x, "/"); l <- c(2, 3); h <- l * x
  native_environment <- environment(gloria_runtime$wlv_solve_leontief)
  result <- gloria$wlv_gloria_solve(A, flows, stats::setNames(l, labels), h, c(TRUE, TRUE),
    x, labels, gloria_runtime, "gloria-scale-test", 2010L)
  determinant <- (1 - A[1, 1]) * (1 - A[2, 2]) - A[1, 2] * A[2, 1]
  expected <- c(((1 - A[2, 2]) * l[1] + A[2, 1] * l[2]) / determinant,
    (A[1, 2] * l[1] + (1 - A[1, 1]) * l[2]) / determinant)
  testthat::expect_equal(as.numeric(result$lambda), expected, tolerance = 1e-14)
  testthat::expect_false(result$numerical_acceptance$original_gate_passed)
  testthat::expect_false(result$numerical_acceptance$native_original_certificate_passed)
  testthat::expect_true(result$numerical_acceptance$scaled_native_certificate_passed)
  testthat::expect_match(result$numerical_certificate$native_original_rejection, "near-singular")
  cert <- result$numerical_certificate$original_forward_certificate
  testthat::expect_true(cert$passed)
  testthat::expect_lte(cert$relative_to_exact_original_solution_bound, 1e-8)
  testthat::expect_identical(cert$original_normwise_forward_error_bound,
    cert$relative_to_exact_original_solution_bound)
  testthat::expect_lte(cert$original_relative_to_candidate_error_bound,
    cert$relative_to_exact_original_solution_bound)
  testthat::expect_match(cert$componentwise_denominator, "candidate lambda")
  testthat::expect_false(cert$original_rcond_gate_reclassified)
  testthat::expect_true(cert$helper_auxiliary_zero_excluded)
  testthat::expect_true(all(result$lambda_absolute_error_bound >= 0))
  testthat::expect_true(all(result$posteriori_witness > 0))
  testthat::expect_identical(environment(gloria_runtime$wlv_solve_leontief), native_environment)
  testthat::expect_identical(result$numerical_acceptance$lambda_fingerprint,
    gloria_runtime$wlv_lambda_fingerprint(result$lambda, labels))
})

testthat::test_that("a scaled LU candidate does not claim either rejected native certificate", {
  x <- c(1e-6, 1e6); labels <- c("BRA :: S1", "USA :: S1")
  B <- matrix(c(0.2, 0.05, 0.15, 0.1), 2L)
  flows <- sweep(B, 1L, x, "*")
  A <- sweep(flows, 2L, x, "/"); l <- c(2, 3)
  runtime <- gloria_runtime
  # Exercise the already-rejected scaled gate branch without relaxing a gate
  # or requiring another large matrix. The certificate still uses original A/l.
  runtime$wlv_solve_leontief <- function(...) stop(
    "Leontief system is numerically near-singular (synthetic rejected-gate fixture)", call. = FALSE)
  result <- gloria$wlv_gloria_solve(A, flows, stats::setNames(l, labels), l * x,
    c(TRUE, TRUE), x, labels, runtime, "gloria-rejected-scale-test", 2010L)
  testthat::expect_false(result$numerical_acceptance$original_gate_passed)
  testthat::expect_false(result$numerical_acceptance$native_original_certificate_passed)
  testthat::expect_false(result$numerical_acceptance$scaled_native_certificate_passed)
  testthat::expect_true(result$numerical_certificate$original_forward_certificate$passed)
  testthat::expect_match(result$numerical_certificate$native_scaled_rejection, "near-singular")
  testthat::expect_lte(result$numerical_certificate$original_forward_certificate$
    relative_to_exact_original_solution_bound, 1e-8)
})

testthat::test_that("exact original zero-input equations reconstruct without a sign tolerance", {
  A <- matrix(c(0.2, 0.1, 0, 0), 2L)
  direct <- c(2, 0); labels <- c("BRA :: 1", "ERI :: 74")
  candidate <- c(2.5, -1.4879096147725792e-9)
  result <- gloria$wlv_gloria_structural_zero_candidate(A, direct, candidate, labels)
  testthat::expect_identical(result$lambda, c(2.5, 0))
  testthat::expect_identical(result$audit$changed_coordinates$label, "ERI :: 74")
  testthat::expect_identical(result$audit$changed_coordinates$before, candidate[2L])
  testthat::expect_equal(result$audit$changed_components, 1)
  testthat::expect_false(result$audit$tolerance_used)
  # A zero direct requirement alone never licenses replacing the candidate.
  A[1, 2] <- .Machine$double.xmin
  untouched <- gloria$wlv_gloria_structural_zero_candidate(A, direct, candidate, labels)
  testthat::expect_identical(untouched$lambda, candidate)
  testthat::expect_equal(untouched$audit$changed_components, 0)
  # Nonzero RHS is reconstructed from the exact identity, never clipped to zero.
  A[, 2] <- 0; direct[2] <- 3
  testthat::expect_equal(gloria$wlv_gloria_structural_zero_candidate(A, direct, candidate, labels)$lambda[2], 3)
})

testthat::test_that("CSV output preserves all source binary64 digits and missing values", {
  original_ctype <- Sys.getlocale("LC_CTYPE")
  if (.Platform$OS.type == "windows") suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
  path <- tempfile("gloria-csv-roundtrip-", fileext = ".csv")
  value <- data.frame(country = c("BRA", "PRK", "USA", "AGO"),
    label = c("Caf\u00e9 e produ\u00e7\u00e3o", "Information", "Agriculture", "Mining"),
    people = c(12345678.901234567, 969.026396503681 + 3692.02297299362,
      1.93208400245825e-08, NA_real_),
    lambda = c(0.12345678901234567, 9.876543210987654e-12, 0, NA_real_),
    sector = 1:4, active = c(TRUE, FALSE, TRUE, FALSE))
  tryCatch({
    testthat::expect_true(gloria_runner$wlv_gloria_write_csv(value, path))
    back <- utils::read.csv(path, check.names = FALSE, stringsAsFactors = FALSE,
      encoding = "UTF-8", colClasses = c("character", "character", "numeric", "numeric", "integer", "logical"))
    testthat::expect_identical(back$people, value$people)
    testthat::expect_identical(back$lambda, value$lambda)
    testthat::expect_identical(back$label, value$label)
    testthat::expect_identical(back$active, value$active)
  }, finally = {
    unlink(path)
    suppressWarnings(Sys.setlocale("LC_CTYPE", original_ctype))
  })
})

testthat::test_that("source decimal CSV values preserve the real correctly rounded binary64 lexemes", {
  path <- tempfile("gloria-source-decimal-", fileext = ".csv")
  on.exit(unlink(path))
  writeLines(c("country,sector,people,cfc,hours,empty,flag,label",
    "BGD,101,415111.5477559469,-0.089816,1.93208400245825e-08,,TRUE,Information",
    "ARE,63,0,0,0,,FALSE,Services"), path, useBytes = TRUE)
  original <- gloria_runner$wlv_gloria_read_csv(path)
  # Independent Python float.hex oracle recorded in the real source audit.
  expected_people <- 0x1.9561e30e6ef59p+18
  expected_cfc <- -0x1.6fe2e6ea85447p-4
  testthat::expect_identical(original$people[1L], expected_people)
  testthat::expect_identical(original$cfc[1L], expected_cfc)
  testthat::expect_identical(original$sector, c("101", "63"))
  testthat::expect_identical(original$flag, c(TRUE, FALSE))
  testthat::expect_true(all(is.na(original$empty)))
  testthat::expect_true(gloria_runner$wlv_gloria_write_csv(original, path))
  recovered <- gloria_runner$wlv_gloria_read_csv(path)
  testthat::expect_identical(recovered, original)
  writeLines(c("v", "1e9999"), path, useBytes = TRUE)
  testthat::expect_error(gloria_runner$wlv_gloria_read_csv(path, "numeric"), "Nonfinite")
  writeLines(c("v", "not-a-number"), path, useBytes = TRUE)
  testthat::expect_error(gloria_runner$wlv_gloria_read_csv(path, "numeric"), "Invalid decimal")
})
