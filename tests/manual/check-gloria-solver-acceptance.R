# Independent reduced integration check; never reads or changes annual inputs.
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 2L)
root <- normalizePath(args[[1]], winslash = "/", mustWork = TRUE)
campaign <- normalizePath(Sys.getenv("WLV_CAMPAIGN_ROOT"), winslash = "/", mustWork = TRUE)
output <- args[[2]]
stopifnot(startsWith(normalizePath(dirname(output), winslash = "/", mustWork = TRUE), paste0(campaign, "/")),
  !dir.exists(output))
hash <- function(path) {
  stream <- file(path, "rb"); on.exit(close(stream))
  unname(unclass(as.character(openssl::sha256(stream))))
}
paths <- c("scripts/lib/gloria_solver.R", "scripts/lib/eora_schur_certificate.R",
  "scripts/lib/leontief_diagnostics.R", "tests/manual/check-gloria-solver-acceptance.R")
hashes <- setNames(vapply(file.path(root, paths), hash, character(1L)), paths)
bootstrap <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/runtime_bootstrap.R"), bootstrap)
runtime <- as.list(bootstrap$wlv_load_runtime(root))
library <- new.env(parent = baseenv())
for (path in c("gloria_calculation.R", "gloria_solver.R", "eora_schur_certificate.R"))
  sys.source(file.path(root, "scripts/lib", path), library)
runtime$wlv_eora_schur_certificate <- library$wlv_eora_schur_certificate

# Insert two inactive coordinates among three active coordinates. This checks
# full-vector alignment and fingerprints without a second native annual solve.
active <- c(TRUE, FALSE, TRUE, FALSE, TRUE)
labels <- paste0("REDUCED::", 1:5)
x <- c(0.0000013, 7345.123, 2100000000.1)
h <- c(7.1301, 0.3007, 1111111.7)
seed <- matrix(c(.1,.2,.05,.02,.3,.05,.07,.1,.2), 3L, byrow = TRUE)
flows <- sweep(seed, 1L, x, "*")
A <- sweep(flows, 2L, x, "/")
dimnames(A) <- list(labels[active], labels[active])
full_x <- rep(1, 5); full_x[active] <- x
full_h <- rep(0, 5); full_h[active] <- h
direct <- setNames(rep(0, 5), labels); direct[active] <- h / x
result <- library$wlv_gloria_solve(A, flows, direct, full_h, active,
  full_x, labels, runtime, "gloria-solver-independent-reduced", 2010)
accepted <- result$numerical_acceptance
cert <- result$numerical_certificate
stopifnot(identical(names(result$lambda), labels), all(result$lambda[!active] == 0),
  all(result$lambda_absolute_error_bound[!active] == 0), all(is.na(result$posteriori_witness[!active])),
  identical(accepted$method, "output_scaled_original_posteriori"), isTRUE(accepted$accepted),
  identical(accepted$original_gate_passed, FALSE), identical(accepted$native_original_certificate_passed, FALSE),
  identical(cert$original_forward_certificate$original_rcond_gate_reclassified, FALSE),
  cert$original_forward_certificate$relative_to_exact_original_solution_bound <= 1e-8,
  identical(cert$lambda_fingerprint, runtime$wlv_lambda_fingerprint(result$lambda, labels)))
dir.create(output)
saveRDS(result, file.path(output, "reduced-solution.rds"))
stopifnot(identical(readRDS(file.path(output, "reduced-solution.rds")), result),
  identical(hashes, setNames(vapply(file.path(root, paths), hash, character(1L)), paths)))
receipt <- list(schema = "wlv-gloria-solver-independent-reduced/1", actual_annual_execution = FALSE,
  inactive_coordinates = which(!active), inactive_lambda_exact_zero = TRUE,
  inactive_bounds_exact_zero = TRUE, inactive_witness_not_applicable = TRUE,
  full_lambda_fingerprint_matches = TRUE, original_native_gate_passed = FALSE,
  original_rcond_reclassified = FALSE, acceptance = accepted,
  original_certificate = cert$original_forward_certificate,
  numerical_source_hashes = as.list(hashes),
  solution_rds_sha256 = hash(file.path(output, "reduced-solution.rds")), exact_rds_round_trip = TRUE)
jsonlite::write_json(receipt, file.path(output, "receipt.json"), pretty = TRUE, auto_unbox = TRUE, digits = 17, na = "null")
cat(jsonlite::toJSON(accepted, auto_unbox = TRUE), "\n")
