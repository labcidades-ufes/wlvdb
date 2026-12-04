# Native first; original-coordinate posteriori acceptance after rcond rejection.
# The global solver, policy, source flows and classification are intact.
wlv_gloria_structural_zero_candidate <- function(A, direct, candidate, labels) {
  wlv_gloria_assert(all(is.finite(A)) && all(A >= 0) &&
    length(direct) == ncol(A) && length(candidate) == ncol(A) && length(labels) == ncol(A),
    "Structural reconstruction requires conformable nonnegative original coefficients.")
  # With nonnegative stored A, a zero column sum means EVERY coefficient is
  # exactly zero. The original equation then is exactly lambda_j = direct_j.
  # No sign, size or tolerance of the candidate determines this identity.
  exact_zero_inputs <- colSums(A) == 0
  reconstructed <- candidate
  reconstructed[exact_zero_inputs] <- direct[exact_zero_inputs]
  changed <- which(is.na(candidate) != is.na(reconstructed) |
    (!is.na(candidate) & !is.na(reconstructed) & candidate != reconstructed))
  list(lambda = reconstructed, audit = list(
    identity = "Original A[,j] exactly zero implies original lambda_j=l_j",
    input_columns_exactly_zero = sum(exact_zero_inputs), changed_components = length(changed),
    tolerance_used = FALSE,
    changed_coordinates = data.frame(label = labels[changed], before = candidate[changed],
      after = reconstructed[changed], direct = direct[changed], stringsAsFactors = FALSE)))
}

wlv_gloria_solve <- function(A, flows, direct, hours, active, output, labels, runtime, method, year) {
  native <- tryCatch(runtime$wlv_solve_leontief(A, direct, productive = active,
    gross_output = stats::setNames(output, labels), method = method, year = year),
    error = function(condition) {
      reason <- conditionMessage(condition)
      if (!grepl("^Leontief system is numerically near-singular", reason)) stop(condition)
      list(native_rejection = reason)
    })
  if (is.null(native$native_rejection)) {
    native$numerical_acceptance <- list(method = "native_original", accepted = TRUE,
      original_gate_passed = TRUE, native_original_certificate_passed = TRUE,
      scaled_native_certificate_passed = FALSE, forward_error_budget = 1e-8,
      lambda_fingerprint = runtime$wlv_lambda_fingerprint(native$lambda, labels))
    native$numerical_certificate <- list(schema = "wlv-gloria-numerical-certificate/1",
      acceptance = native$numerical_acceptance,
      lambda_fingerprint = native$numerical_acceptance$lambda_fingerprint,
      original_diagnostics = native$diagnostics)
    return(native)
  }
  assert <- wlv_gloria_assert
  assert(all(is.finite(A)) && all(A >= 0) && all(diag(A) < 1),
    "Output-scaled posteriori acceptance requires nonnegative original A with diagonal below one.")
  assert(is.function(runtime$wlv_eora_schur_certificate), "Original-coordinate certificate service is required.")
  x <- output[active]; l <- direct[active]; p <- length(x)
  assert(all(A == 0 | A >= .Machine$double.xmin) && all(l == 0 | l >= .Machine$double.xmin),
    "Output-scaled certificate does not accept subnormal original coefficients.")
  B <- sweep(flows, 1L, x, "/")
  dimnames(B) <- list(labels[active], labels[active])
  h <- stats::setNames(ifelse(active, hours, 0), labels)
  factor <- NULL
  # This private closure retains the native LU, delegates every factor solve
  # unchanged and returns exactly its values. Global code/policy is untouched.
  private <- new.env(parent = environment(runtime$wlv_solve_leontief))
  factor_solve <- runtime$wlv_leontief_factor_solve
  private$wlv_leontief_factor_solve <- function(factorization, right_hand_side) {
    values <- factor_solve(factorization, right_hand_side)
    factor <<- factorization
    values
  }
  scaled_solver <- runtime$wlv_solve_leontief
  environment(scaled_solver) <- private
  scaled_rejection <- NULL
  scaled <- tryCatch(scaled_solver(B, h, productive = active,
    gross_output = stats::setNames(output, labels), method = paste0(method, "-output-scaled"), year = year),
    error = function(condition) {
      reason <- conditionMessage(condition)
      if (!grepl("^Leontief system is numerically near-singular", reason)) stop(condition)
      scaled_rejection <<- reason
      NULL
    })
  if (is.null(scaled)) {
    factor <- runtime$wlv_leontief_factor(t(diag(p) - B))
    assert(!is.null(factor), "Scaled LU candidate factorization is unavailable.")
    q <- runtime$wlv_leontief_factor_solve(factor, hours[active])
    scaled_diagnostics <- NULL
  } else {
    q <- as.numeric(scaled$lambda[active])
    scaled_diagnostics <- scaled$diagnostics
  }
  lambda <- q / x
  structural <- wlv_gloria_structural_zero_candidate(A, l, lambda, labels[active])
  lambda <- structural$lambda
  assert(all(is.finite(lambda)) && all(lambda >= 0) && max(lambda) > 0 && !is.null(factor),
    "Scaled candidate lambda must be finite, nonnegative and nonzero.")
  # Rounded B/h are never treated as bitwise similar to stored original A/l.
  magnitude <- lambda + as.numeric(crossprod(A, lambda)) + l
  positive_rhs <- magnitude + max(magnitude) * .Machine$double.eps
  witness_q <- runtime$wlv_leontief_factor_solve(factor, x * positive_rhs)
  witness <- as.numeric(witness_q / x)
  assert(all(is.finite(witness)) && all(witness >= .Machine$double.xmin),
    "Scaled candidate witness must be finite, positive and normal.")
  certificate <- runtime$wlv_eora_schur_certificate(matrix(0, p, 1L), A, matrix(0, 1L, p),
    0, l, 0, lambda, witness, forward_error_budget = 1e-8)
  eps <- .Machine$double.eps; tiny <- .Machine$double.xmin
  up <- function(value) value * (1 + 16 * eps) + 16 * tiny
  bound <- certificate$bound_O
  alpha <- up(max(bound) / max(lambda))
  denominator <- (1 - alpha) * (1 - 16 * eps) - 16 * tiny
  exact_relative <- if (denominator > 0) up(alpha / denominator) else Inf
  assert(is.finite(exact_relative) && exact_relative <= 1e-8,
    "Guarded ORIGINAL-coordinate error bound exceeds the unchanged 1e-8 budget.")
  componentwise <- rep(Inf, p)
  positive <- lambda > 0
  componentwise[positive] <- up(bound[positive] / lambda[positive])
  componentwise[!positive & bound == 0] <- 0
  certificate$schema <- "wlv-gloria-original-posteriori-error-bound/1"
  certificate$scope <- "Original active GLORIA source coordinates; helper auxiliary zero excluded"
  certificate$norm <- "infinity relative to exact solution of supplied floating-point original A and l"
  certificate$original_relative_to_candidate_error_bound <- alpha
  certificate$original_normwise_forward_error_bound <- exact_relative
  certificate$relative_to_exact_original_solution_bound <- exact_relative
  certificate$original_absolute_error_bound_max <- max(bound)
  certificate$original_componentwise_forward_error_bound_max <- NULL
  certificate$original_componentwise_relative_to_candidate_error_bound_max <- if (all(is.finite(componentwise))) max(componentwise) else NA_real_
  certificate$componentwise_denominator <- "supplied candidate lambda, component by component"
  certificate$componentwise_within_budget <- all(componentwise <= 1e-8)
  certificate$zero_solution_components <- sum(!positive)
  certificate$forward_error_budget <- 1e-8
  certificate$passed <- TRUE
  certificate$bound_I <- NULL; certificate$bound_O <- NULL
  certificate$helper_auxiliary_zero_excluded <- TRUE
  certificate$witness_strategy <- "original_equation_magnitude_rhs_output_scaled"
  certificate$original_rcond_gate_reclassified <- FALSE
  full_lambda <- full_bound <- numeric(length(output))
  full_lambda[active] <- lambda; full_bound[active] <- bound
  full_witness <- rep(NA_real_, length(output)); full_witness[active] <- witness
  names(full_lambda) <- labels
  fingerprint <- runtime$wlv_lambda_fingerprint(full_lambda, labels)
  acceptance <- list(method = "output_scaled_original_posteriori", accepted = TRUE,
    original_gate_passed = FALSE, native_original_certificate_passed = FALSE,
    scaled_native_certificate_passed = !is.null(scaled), forward_error_budget = 1e-8,
    lambda_fingerprint = fingerprint)
  envelope <- list(schema = "wlv-gloria-numerical-certificate/1", acceptance = acceptance,
    lambda_fingerprint = fingerprint, native_original_rejection = native$native_rejection,
    native_scaled_rejection = scaled_rejection, scaled_diagnostics = scaled_diagnostics,
    original_forward_certificate = certificate,
    structural_zero_reconstruction = structural$audit,
    original_witness_fingerprint = runtime$wlv_lambda_fingerprint(witness, labels[active]),
    source_operator = "Supplied floating-point original productive A and direct l; no rebalancing",
    scaling = "Initial candidate lambda=q/x from B=effective monetary flows/row(x); original zero-input columns reconstruct lambda_j=l_j; witness=wq/x; original residual separately guarded")
  residual <- lambda - as.numeric(crossprod(A, lambda)) - l
  diagnostics <- if (!is.null(scaled_diagnostics)) scaled_diagnostics else data.frame(
    method = paste0(method, "-scaled-lu-candidate"), year = as.character(year),
    productive_dimension = p, forward_error_budget = 1e-8)
  diagnostics$native_original_certificate_passed <- FALSE
  diagnostics$native_scaled_certificate_passed <- !is.null(scaled)
  diagnostics$original_certificate_passed <- TRUE
  diagnostics$original_exact_relative_error_bound <- exact_relative
  diagnostics$original_absolute_residual_max <- max(abs(residual))
  diagnostics$original_lambda_fingerprint <- fingerprint
  list(lambda = full_lambda, lambda_absolute_error_bound = full_bound,
    posteriori_witness = full_witness, diagnostics = diagnostics,
    numerical_acceptance = acceptance, numerical_certificate = envelope)
}
