# Isolated candidate from output scaling; acceptance proves ORIGINAL A and l.
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) %in% c(8L, 10L))
opts <- stats::setNames(as.list(args[seq.int(2L, length(args), 2L)]), sub("^--", "", args[seq.int(1L, length(args), 2L)]))
stopifnot(all(c("input", "labour", "rejection", "output") %in% names(opts)),
  all(names(opts) %in% c("input", "labour", "rejection", "output", "candidate")))
root <- normalizePath(getwd(), winslash = "/", mustWork = TRUE)
Sys.setenv(RENV_PROJECT = root); source(file.path(root, "renv/activate.R"), local = TRUE)
if (.Platform$OS.type == "windows") suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
campaign <- normalizePath(Sys.getenv("WLV_CAMPAIGN_ROOT"), winslash = "/", mustWork = TRUE)
stopifnot(dirname(campaign) == file.path(root, "temp"), basename(campaign) != "054")
output <- normalizePath(opts$output, winslash = "/", mustWork = FALSE)
stopifnot(startsWith(output, paste0(campaign, "/")), !dir.exists(output))
dir.create(output)
sha <- function(path) {
  stream <- file(path, "rb"); on.exit(close(stream))
  unname(unclass(as.character(openssl::sha256(stream))))
}
metadata <- jsonlite::fromJSON(file.path(opts$input, "metadata.json"))
for (name in c("Z.bin", "nodes.csv")) stopifnot(sha(file.path(opts$input, name)) == metadata$files[[name]]$sha256)
nodes <- read.csv(file.path(opts$input, "nodes.csv"), stringsAsFactors = FALSE, colClasses = c(country = "character", sector = "character"))
labour <- read.csv(opts$labour, stringsAsFactors = FALSE, colClasses = c(country = "character", sector = "character"))
keys <- function(frame) paste(frame$country, frame$sector, sep = "\t")
labour <- labour[match(keys(nodes), keys(labour)), ]
stopifnot(identical(keys(nodes), keys(labour)))
rejection <- jsonlite::fromJSON(opts$rejection)
stopifnot(grepl("^Leontief system is numerically near-singular", rejection$reason))
stopifnot(sha(opts$labour) == rejection$labour_sha256,
  sha(file.path(opts$input, "nodes.csv")) == rejection$inputs$nodes.csv)
runtime_env <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/runtime_bootstrap.R"), runtime_env)
runtime <- as.list(runtime_env$wlv_load_runtime(root))
certificate_env <- new.env(parent = baseenv())
sys.source(file.path(root, "scripts/lib/eora_schur_certificate.R"), certificate_env)
runtime$wlv_eora_schur_certificate <- certificate_env$wlv_eora_schur_certificate
labels <- paste(nodes$country, nodes$sector, sep = " :: ")
active <- nodes$productive_strict == 1 & nodes$x > 0
indices <- which(active); p <- length(indices)
stream <- file(file.path(opts$input, "Z.bin"), "rb")
Z <- matrix(readBin(stream, "double", n = as.double(nrow(nodes))^2, size = 8L, endian = "little"), nrow(nodes))
close(stream)
raw <- Z[active, active, drop = FALSE]; rm(Z); gc()
x <- nodes$x[active]; h <- labour$hours_total[active]
A <- sweep(raw, 2L, x, "/"); B <- sweep(raw, 1L, x, "/"); rm(raw); gc()
l <- h / x
stopifnot(all(is.finite(A)), all(A >= 0), all(diag(A) < 1), all(is.finite(h)), all(h >= 0))
dimnames(B) <- list(labels[active], labels[active])
full_h <- stats::setNames(ifelse(active, labour$hours_total, 0), labels)
report <- list(schema = "wlv-gloria-output-scaling-experiment/1", year = metadata$year,
  native_original_certificate_passed = FALSE, native_original_rejection = rejection$reason,
  original_rejection_sha256 = sha(opts$rejection), source_input_sha256 = metadata$files$Z.bin$sha256,
  source_flows_unchanged = TRUE, numerical_policy_unchanged = TRUE,
  coefficient_dimension = p, scaling = "q=x*lambda; candidate rawB=Z/row(x); original storedA=Z/col(x), storedl=h/x certified separately")
write_report <- function() jsonlite::write_json(report, file.path(output, "experiment.json"), auto_unbox = TRUE, pretty = TRUE, digits = 17, na = "null")
started <- proc.time()[["elapsed"]]
witness_q <- NULL
# Capture only the unit-RHS witness that the unchanged solver already computes.
# A private closure delegates every factor solve and returns its exact result;
# no installed runtime function, source file, policy or arithmetic is modified.
private <- new.env(parent = environment(runtime$wlv_solve_leontief))
original_factor_solve <- runtime$wlv_leontief_factor_solve
private$wlv_leontief_factor_solve <- function(factorization, right_hand_side) {
  values <- original_factor_solve(factorization, right_hand_side)
  if (is.matrix(right_hand_side) && ncol(right_hand_side) == 2L && all(right_hand_side[, 2L] == 1))
    witness_q <<- as.numeric(values[, 2L])
  values
}
candidate_solver <- runtime$wlv_solve_leontief
environment(candidate_solver) <- private
if (!is.null(opts$candidate)) {
  previous <- readRDS(opts$candidate)
  stopifnot(previous$report$year == metadata$year,
    previous$report$source_input_sha256 == metadata$files$Z.bin$sha256,
    previous$report$native_scaled_certificate_passed,
    identical(previous$active_indices, indices))
  report$native_scaled_certificate_passed <- TRUE
  report$scaled_diagnostics <- previous$report$scaled_diagnostics
  report$previous_candidate <- list(path = opts$candidate, sha256 = sha(opts$candidate))
  lambda <- previous$lambda[active]
  message("Reusing authenticated output-scaled candidate; one B factorization for original-magnitude witness.")
  factor <- runtime$wlv_leontief_factor(t(diag(p) - B))
  stopifnot(!is.null(factor))
  magnitude <- lambda + as.numeric(crossprod(A, lambda)) + l
  positive_rhs <- magnitude + max(magnitude) * .Machine$double.eps
  witness_q <- runtime$wlv_leontief_factor_solve(factor, x * positive_rhs)
  report$witness_strategy <- "original_equation_magnitude_rhs_output_scaled"
} else {
message("Native output-scaled solve dimension ", p, ".")
candidate <- tryCatch(candidate_solver(B, full_h, productive = active,
  gross_output = stats::setNames(nodes$x, labels), method = "gloria-output-scaled-experiment", year = metadata$year),
  error = function(condition) {
    reason <- conditionMessage(condition)
    report$native_scaled_rejection <<- reason
    write_report()
    if (!grepl("^Leontief system is numerically near-singular", reason)) stop(condition)
    NULL
  })
report$native_scaled_certificate_passed <- !is.null(candidate)
if (is.null(candidate)) {
  message("Scaled native rcond gate rejected; obtaining ordinary scaled LU candidate for ORIGINAL posteriori proof.")
  factor <- runtime$wlv_leontief_factor(t(diag(p) - B))
  stopifnot(!is.null(factor))
  values <- runtime$wlv_leontief_factor_solve(factor, cbind(h, rep(1, p)))
  q <- values[, 1L]; witness_q <- values[, 2L]
} else {
  q <- as.numeric(candidate$lambda[active]); report$scaled_diagnostics <- candidate$diagnostics
}
lambda <- q / x
report$witness_strategy <- "output_scaled_unit_rhs"
}
rm(B); gc()
witness <- witness_q / x
stopifnot(all(is.finite(lambda)), all(lambda >= 0), max(lambda) > 0, all(is.finite(witness)), all(witness > 0))
message("Certifying candidate in ORIGINAL supplied A/l coordinates.")
certificate <- runtime$wlv_eora_schur_certificate(matrix(0, p, 1L), A, matrix(0, 1L, p),
  0, l, 0, lambda, witness, forward_error_budget = 1e-8)
eps <- .Machine$double.eps; tiny <- .Machine$double.xmin
up <- function(value) value * (1 + 16 * eps) + 16 * tiny
bound <- certificate$bound_O
alpha <- up(max(bound) / max(lambda))
denominator <- (1 - alpha) * (1 - 16 * eps) - 16 * tiny
exact_relative <- if (denominator > 0) up(alpha / denominator) else Inf
certificate$bound_I <- NULL; certificate$bound_O <- NULL
certificate$original_active_normwise_bound <- alpha
certificate$relative_to_exact_original_solution_bound <- exact_relative
certificate$original_exact_relative_budget_passed <- is.finite(exact_relative) && exact_relative <= 1e-8
report$original_forward_certificate <- certificate
report$passed <- isTRUE(certificate$original_exact_relative_budget_passed)
report$elapsed_seconds <- proc.time()[["elapsed"]] - started
full_lambda <- full_bound <- numeric(nrow(nodes))
full_lambda[active] <- lambda; full_bound[active] <- bound
saveRDS(list(lambda = full_lambda, lambda_absolute_error_bound = full_bound,
  active_witness = witness, active_indices = indices, report = report), file.path(output, "candidate.rds"))
report$candidate_sha256 <- sha(file.path(output, "candidate.rds"))
write_report()
message("Original-coordinate bound: ", format(exact_relative, digits = 17), "; passed=", report$passed)
stopifnot(report$passed)
