# Isolated read-only candidate diagnostic. No economic or numerical gate waived.
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 8L)
opts <- stats::setNames(as.list(args[seq.int(2L, length(args), 2L)]), sub("^--", "", args[seq.int(1L, length(args), 2L)]))
stopifnot(setequal(names(opts), c("input", "labour", "rejection", "output")))
root <- normalizePath(getwd(), winslash = "/", mustWork = TRUE)
Sys.setenv(RENV_PROJECT = root); source(file.path(root, "renv/activate.R"), local = TRUE)
if (.Platform$OS.type == "windows") suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
campaign <- normalizePath(Sys.getenv("WLV_CAMPAIGN_ROOT"), winslash = "/", mustWork = TRUE)
output <- normalizePath(opts$output, winslash = "/", mustWork = FALSE)
stopifnot(dirname(campaign) == file.path(root, "temp"), basename(campaign) != "054",
  startsWith(output, paste0(campaign, "/")), !dir.exists(output))
dir.create(output)
runner <- new.env(parent = baseenv()); sys.source(file.path(root, "scripts/run_gloria_year.R"), runner)
bootstrap <- new.env(parent = baseenv()); sys.source(file.path(root, "scripts/runtime_bootstrap.R"), bootstrap)
runtime <- as.list(bootstrap$wlv_load_runtime(root))
sha <- runner$wlv_gloria_sha
metadata <- jsonlite::fromJSON(file.path(opts$input, "metadata.json"))
rejection <- jsonlite::fromJSON(opts$rejection)
for (name in c("Z.bin", "nodes.csv")) stopifnot(
  sha(file.path(opts$input, name)) == metadata$files[[name]]$sha256,
  sha(file.path(opts$input, name)) == rejection$inputs[[name]])
stopifnot(sha(opts$labour) == rejection$labour_sha256)
nodes <- runner$wlv_gloria_read_csv(file.path(opts$input, "nodes.csv"))
labour <- runner$wlv_gloria_read_csv(opts$labour)
keys <- function(frame) paste(frame$country, frame$sector, sep = "\t")
labour <- labour[match(keys(nodes), keys(labour)), ]
stopifnot(identical(keys(nodes), keys(labour)))
labels <- paste(nodes$country, nodes$sector, sep = " :: ")
active <- nodes$productive_strict == 1 & nodes$x > 0
index <- which(active); p <- length(index); x <- nodes$x[active]
h <- labour$hours_total[active]; l <- h / x
stream <- file(file.path(opts$input, "Z.bin"), "rb")
Z <- matrix(readBin(stream, "double", n = as.double(nrow(nodes))^2, size = 8L, endian = "little"), nrow(nodes))
close(stream)
flows <- Z[active, active, drop = FALSE]; rm(Z); gc()
A <- sweep(flows, 2L, x, "/"); B <- sweep(flows, 1L, x, "/"); rm(flows); gc()
stopifnot(all(is.finite(A)), all(A >= 0), all(diag(A) < 1), all(is.finite(h)), all(h >= 0))
message("Ordinary scaled LU candidate diagnostic: dimension ", p, ".")
started <- proc.time()[["elapsed"]]
factor <- runtime$wlv_leontief_factor(t(diag(p) - B))
stopifnot(!is.null(factor))
values <- runtime$wlv_leontief_factor_solve(factor, cbind(h, rep(1, p)))
lambda <- as.numeric(values[, 1L] / x); unit_witness <- as.numeric(values[, 2L] / x)
rm(B, values); gc()
report <- list(schema = "wlv-gloria-negative-candidate-diagnostic/1", year = metadata$year,
  accepted = FALSE, policy_unchanged = TRUE, source_flows_unchanged = TRUE,
  dimension = p, source_rejection = rejection$reason, original_rejection_sha256 = sha(opts$rejection),
  metadata_sha256 = sha(file.path(opts$input, "metadata.json")), Z_sha256 = metadata$files$Z.bin$sha256,
  nodes_sha256 = metadata$files$nodes.csv$sha256, labour_sha256 = sha(opts$labour),
  finite_count = sum(is.finite(lambda)), nonfinite_count = sum(!is.finite(lambda)),
  negative_count = sum(lambda < 0, na.rm = TRUE), zero_count = sum(lambda == 0, na.rm = TRUE),
  min_lambda = min(lambda), max_lambda = max(lambda), unit_witness_negative_count = sum(unit_witness < 0),
  source_hours_zero_count = sum(h == 0),
  code_sha256 = list(experiment = sha("tests/manual/gloria-negative-candidate.R"),
    solver = sha("scripts/lib/gloria_solver.R"), runner = sha("scripts/run_gloria_year.R")))
if (all(is.finite(lambda))) {
  negative <- which(lambda < 0)
  order <- negative[order(lambda[negative])]
  coordinates <- data.frame(country = nodes$country[index], sector = nodes$sector[index],
    x_usd = x, hours = h, direct_hours_per_usd = l, candidate_lambda = lambda,
    unit_witness = unit_witness, negative = lambda < 0)
  runner$wlv_gloria_write_csv(coordinates, file.path(output, "coordinates.csv"))
  report$most_negative_coordinates <- coordinates[utils::head(order, 30L), ]
  report$negative_nodes_with_zero_hours <- sum(h[negative] == 0)
  residual <- lambda - as.numeric(crossprod(A, lambda)) - l
  report$original_absolute_residual_max <- max(abs(residual))
  report$original_eta_normwise <- max(abs(residual)) /
    (max(colSums(A) + 1 - 2 * diag(A)) * max(abs(lambda)) + max(l))
  v <- pmax(-lambda, 0)
  if (any(v > 0)) {
    eps <- .Machine$double.eps; tiny <- .Machine$double.xmin; pad <- 16 * eps
    up <- function(value) value * (1 + pad) + 16 * tiny
    down <- function(value) pmax(0, value * (1 - pad) - 16 * tiny)
    operations <- p + 2; gamma <- operations * eps / (1 - operations * eps)
    value <- as.numeric(crossprod(A, v))
    stopifnot(all(is.finite(value)), all(value >= 0), gamma < 0.01)
    lower <- down(pmax(0, value - up(operations * 2 * tiny)) / (1 + gamma))
    ratios <- down(lower[v > 0] / v[v > 0])
    alpha <- min(ratios)
    report$nonproductivity <- list(schema = "wlv-original-nonnegative-lower-spectral-bound/1",
      proved = is.finite(alpha) && alpha > 1, alpha_lower = alpha,
      support_count = sum(v > 0), witness = "max(-candidate_lambda, 0)",
      statement = "Original A transpose v >= alpha_lower v; zero v components automatic by original A nonnegativity",
      assumptions = "Exact supplied binary64 original A and v; nonnegative finite operands; guarded IEEE dot and division",
      gamma_dot = gamma, matrix_nonnegative = TRUE)
  }
  saveRDS(list(lambda = lambda, unit_witness = unit_witness,
    negative_witness = v, active_indices = index, labels = labels[active]), file.path(output, "candidate.rds"))
  report$candidate_sha256 <- sha(file.path(output, "candidate.rds"))
  # Reconstruct only equations whose ORIGINAL input column is exactly zero.
  # This is an exact identity lambda_j=l_j, not a numerical sign tolerance.
  zero_inputs <- colSums(A) == 0
  corrected <- lambda
  corrected[zero_inputs] <- l[zero_inputs]
  changed <- which(corrected != lambda)
  report$structural_zero_reconstruction <- list(
    input_columns_exactly_zero = sum(zero_inputs), changed_components = length(changed),
    remaining_negative_components = sum(corrected < 0),
    identity = "Original A[,j] exactly zero implies original lambda_j=l_j",
    changed_coordinates = data.frame(country = nodes$country[index[changed]],
      sector = nodes$sector[index[changed]], before = lambda[changed], after = corrected[changed]))
  if (all(corrected >= 0)) {
    certificate_env <- new.env(parent = baseenv())
    sys.source(file.path(root, "scripts/lib/eora_schur_certificate.R"), certificate_env)
    magnitude <- corrected + as.numeric(crossprod(A, corrected)) + l
    rhs <- magnitude + max(magnitude) * .Machine$double.eps
    wq <- runtime$wlv_leontief_factor_solve(factor, x * rhs)
    witness <- as.numeric(wq / x)
    certificate <- certificate_env$wlv_eora_schur_certificate(matrix(0, p, 1L), A,
      matrix(0, 1L, p), 0, l, 0, corrected, witness, forward_error_budget = 1e-8)
    eps <- .Machine$double.eps; tiny <- .Machine$double.xmin
    up <- function(value) value * (1 + 16 * eps) + 16 * tiny
    bound <- certificate$bound_O
    alpha <- up(max(bound) / max(corrected))
    denominator <- (1 - alpha) * (1 - 16 * eps) - 16 * tiny
    exact_relative <- if (denominator > 0) up(alpha / denominator) else Inf
    certificate$bound_I <- NULL; certificate$bound_O <- NULL
    certificate$relative_to_candidate_original_solution_bound <- alpha
    certificate$relative_to_exact_original_solution_bound <- exact_relative
    certificate$original_normwise_forward_error_bound <- exact_relative
    certificate$norm <- "infinity relative to exact solution of supplied floating-point original A and l"
    certificate$passed <- is.finite(exact_relative) && exact_relative <= 1e-8
    report$structural_zero_reconstruction$original_certificate <- certificate
    saveRDS(list(lambda = corrected, witness = witness, bound = bound,
      active_indices = index, labels = labels[active]), file.path(output, "structural-zero-candidate.rds"))
    report$structural_zero_reconstruction$candidate_sha256 <- sha(file.path(output, "structural-zero-candidate.rds"))
  }
}
report$elapsed_seconds <- proc.time()[["elapsed"]] - started
jsonlite::write_json(report, file.path(output, "diagnostic.json"), pretty = TRUE,
  auto_unbox = TRUE, digits = 17, na = "null")
message("Candidate negatives: ", report$negative_count, "; minimum: ", format(report$min_lambda, digits = 17))
if (!is.null(report$nonproductivity)) message("Original guarded spectral lower bound: ",
  format(report$nonproductivity$alpha_lower, digits = 17), "; nonproductivity proved=", report$nonproductivity$proved)
