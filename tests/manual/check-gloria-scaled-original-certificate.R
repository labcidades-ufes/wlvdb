# Reduced representation proof only; no annual dataset or pipeline is changed.
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 2L)
root <- normalizePath(args[[1]], winslash = "/", mustWork = TRUE)
output <- args[[2]]
stopifnot(startsWith(normalizePath(dirname(output), winslash = "/", mustWork = TRUE),
  paste0(normalizePath(Sys.getenv("WLV_CAMPAIGN_ROOT"), winslash = "/", mustWork = TRUE), "/")))
if (dir.exists(output)) {
  # Resume only the known unauthenticated partial receipt from serialization.
  stopifnot(all(list.files(output) %in% c("binary64-inputs.json", "proof.json")),
    !file.exists(file.path(output, "proof.json")) || file.info(file.path(output, "proof.json"))$size == 0)
} else dir.create(output)
bootstrap <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/runtime_bootstrap.R"), bootstrap)
runtime <- as.list(bootstrap$wlv_load_runtime(root))
services <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/lib/eora_schur_certificate.R"), services)

x <- c(0.0000013, 7345.123, 2100000000.1)
h <- c(7.1301, 0.3007, 1111111.7)
seed <- matrix(c(.1,.2,.05,.02,.3,.05,.07,.1,.2), 3L, byrow = TRUE)
Z <- sweep(seed, 1L, x, "*")
A <- sweep(Z, 2L, x, "/")
Braw <- sweep(Z, 1L, x, "/")
l <- h / x
labels <- c("AAA::1", "AAA::2", "BBB::1")
dimnames(A) <- dimnames(Braw) <- list(labels, labels)
names(x) <- names(h) <- names(l) <- labels
original_gate <- tryCatch({
  runtime$wlv_solve_leontief(A, l, productive = rep(TRUE, 3), gross_output = x,
    method = "gloria-scaling-reduced-original", year = 2010)
  "unexpectedly_passed"
}, error = function(error) conditionMessage(error))
nativeB <- runtime$wlv_solve_leontief(Braw, h, productive = rep(TRUE, 3), gross_output = x,
  method = "gloria-scaling-reduced-q", year = 2010)
q <- as.numeric(nativeB$lambda)
lambda <- q / x
wB <- as.numeric(solve(t(diag(1, 3) - Braw), rep(1, 3)))
wA <- wB / x
certificate <- function(candidate, witness) services$wlv_eora_schur_certificate(
  matrix(0, 3, 1), A, matrix(0, 1, 3), 0, as.numeric(l), 0, as.numeric(candidate), as.numeric(witness))
good <- certificate(lambda, wA)
bad_candidate <- certificate(lambda * 1.0001, wA)
bad_witness <- tryCatch({certificate(lambda, wB); "unexpectedly_passed"},
  error = function(error) conditionMessage(error))
alpha <- good$original_normwise_forward_error_bound
padding <- 16 * .Machine$double.eps
denominator_lower <- (1 - alpha) * (1 - padding) - 16 * .Machine$double.xmin
exact_relative_upper <- (alpha / denominator_lower) * (1 + padding) + 16 * .Machine$double.xmin
stopifnot(good$passed, exact_relative_upper <= 1e-8, !bad_candidate$passed,
          bad_witness != "unexpectedly_passed", original_gate != "unexpectedly_passed")
strings <- function(value) unname(sprintf("%.17g", as.numeric(value)))
reference <- list(n = 3, x = strings(x), h = strings(h), l = strings(l),
  A_column_major = strings(A), Braw_column_major = strings(Braw),
  lambda_candidate = strings(lambda), witness_original = strings(wA),
  original_component_error_bounds = strings(good$bound_O))
jsonlite::write_json(reference, file.path(output, "binary64-inputs.json"), auto_unbox = TRUE,
  pretty = TRUE, na = "null", digits = NA)
receipt <- list(schema = "wlv-gloria-scaled-original-reduced-proof/1", actual_annual_execution = FALSE,
  original_rcond = base::rcond(t(diag(1, 3) - A), norm = "I"), original_native_gate = original_gate,
  scaled_native_diagnostics = nativeB$diagnostics, original_guarded_certificate_passed = good$passed,
  original_error_relative_to_candidate_bound = alpha,
  original_error_relative_to_exact_solution_bound = exact_relative_upper,
  original_componentwise_error_bound_max_without_dummy = max(good$bound_O / lambda),
  original_absolute_error_bound_max = max(good$bound_O), witness_slack_min = good$witness_guarded_slack_min,
  deliberately_perturbed_candidate_rejected = !bad_candidate$passed,
  unscaled_witness_rejected = bad_witness,
  machine_similarity_bitwise_equal = identical(unname(Braw), unname(sweep(sweep(A, 2L, x, "*"), 1L, x, "/"))),
  machine_rhs_bitwise_equal = identical(unname(h), unname(x * l)),
  original_rcond_reclassified = FALSE,
  scientific_scope = "Original stored binary64 A/l equations; scaled solve constructs a candidate only",
  code_sha256 = lapply(c("scripts/lib/leontief_diagnostics.R", "scripts/lib/eora_schur_certificate.R",
    "tests/manual/check-gloria-scaled-original-certificate.R"), function(path) {
      stream <- file(file.path(root, path), "rb"); on.exit(close(stream))
      list(path = path, sha256 = unname(unclass(as.character(openssl::sha256(stream)))))
    }))
jsonlite::write_json(receipt, file.path(output, "proof.json"), auto_unbox = TRUE, pretty = TRUE,
  na = "null", digits = NA)
cat(jsonlite::toJSON(list(original_rcond = receipt$original_rcond,
  scaled_rcond = nativeB$diagnostics$rcond, original_bound_exact = exact_relative_upper,
  componentwise_bound = receipt$original_componentwise_error_bound_max_without_dummy,
  raw_similarity_bitwise = receipt$machine_similarity_bitwise_equal,
  raw_rhs_bitwise = receipt$machine_rhs_bitwise_equal), auto_unbox = TRUE, digits = NA), "\n")
