# A posteriori error bounds for a nonnegative mixed SUT system with A_II=0.
# The helper does not solve, change a mask, or waive an original rcond gate.
# It verifies a supplied positive witness against the ORIGINAL B, C, D blocks.
wlv_eora_schur_certificate <- function(
    B, C, D, l_I, l_O, lambda_I, lambda_O, witness,
    forward_error_budget = 1e-8) {
  fail <- function(message) stop(message, call. = FALSE)
  finite_nonnegative <- function(value) {
    is.numeric(value) && length(value) > 0L &&
      all(is.finite(value)) && all(value >= 0)
  }
  if (!all(vapply(list(B, C, D), function(value)
      is.matrix(value) && finite_nonnegative(value), logical(1L))))
    fail("Schur error certificate requires finite nonnegative original blocks.")
  nO <- nrow(B); nI <- ncol(B)
  if (!identical(dim(C), c(nO, nO)) || !identical(dim(D), c(nI, nO)))
    fail("Schur error certificate has incompatible original block dimensions.")
  vectors <- list(l_I = l_I, l_O = l_O, lambda_I = lambda_I,
                  lambda_O = lambda_O, witness = witness)
  if (!all(vapply(vectors, finite_nonnegative, logical(1L))) ||
      length(l_I) != nI || length(lambda_I) != nI ||
      length(l_O) != nO || length(lambda_O) != nO || length(witness) != nO ||
      any(witness <= 0))
    fail("Schur error certificate requires conformable nonnegative vectors and a positive witness.")
  if (!is.numeric(forward_error_budget) || length(forward_error_budget) != 1L ||
      !is.finite(forward_error_budget) || forward_error_budget <= 0 || forward_error_budget > 1)
    fail("Invalid Schur forward error budget.")

  # Use machine epsilon, twice the usual unit roundoff, conservatively.
  # Padding also covers elementary-operation rounding. The additive floor
  # bounds gradual-underflow errors; overflow always rejects the certificate.
  eps <- .Machine$double.eps
  tiny <- .Machine$double.xmin
  padding <- 16 * eps
  check_finite <- function(value) {
    if (any(!is.finite(value))) fail("Overflow in guarded Schur certificate arithmetic.")
    value
  }
  up <- function(value) check_finite(value * (1 + padding) + 16 * tiny)
  down_nonnegative <- function(value) pmax(0, check_finite(value * (1 - padding) - 16 * tiny))
  dot_bounds <- function(matrix, vector) {
    # The exact dot products of the supplied floating-point inputs lie in
    # these intervals under IEEE round-to-nearest BLAS arithmetic. Unlike
    # abs(fl(dot)), an upper endpoint remains valid through cancellation-free
    # nested products used below.
    operations <- as.double(nrow(matrix)) + 2
    gamma <- operations * eps / (1 - operations * eps)
    if (!is.finite(gamma) || gamma >= 0.01)
      fail("Schur dot product is too long for the guarded arithmetic model.")
    value <- check_finite(as.numeric(crossprod(matrix, vector)))
    if (any(value < 0)) fail("Negative BLAS result for a nonnegative Schur dot product.")
    if (all(vector == 0)) return(list(lower = value, upper = value))
    underflow <- up(operations * 2 * tiny)
    list(lower = down_nonnegative(pmax(0, value - underflow) / (1 + gamma)),
         upper = up((value + underflow) / (1 - gamma)))
  }
  interval_sum <- function(first, second) {
    list(lower = down_nonnegative(first$lower + second$lower),
         upper = up(first$upper + second$upper))
  }
  exact_interval <- function(value) list(lower = value, upper = value)
  residual_bound <- function(left, right) {
    # The equation residual is left minus an exact value inside right.
    endpoints <- pmax(abs(left - right$lower), abs(left - right$upper))
    up(endpoints + padding * up(abs(left) + right$upper) + 16 * tiny)
  }

  # Witness slack for K=C+BD, evaluated as nested ORIGINAL-block products.
  Bw <- dot_bounds(B, witness)
  DBw <- list(lower = dot_bounds(D, Bw$lower)$lower,
              upper = dot_bounds(D, Bw$upper)$upper)
  Kw <- interval_sum(dot_bounds(C, witness), DBw)
  slack_lower <- check_finite(witness - Kw$upper -
    padding * up(abs(witness) + Kw$upper) - 16 * tiny)
  slack_lower <- slack_lower * (1 - padding)
  if (any(slack_lower <= 0))
    fail("Original-block Schur witness has no positive guarded slack.")

  rhs_I <- interval_sum(dot_bounds(B, lambda_O), exact_interval(l_I))
  rhs_O <- interval_sum(interval_sum(dot_bounds(C, lambda_O),
                                   dot_bounds(D, lambda_I)), exact_interval(l_O))
  residual_I_upper <- residual_bound(lambda_I, rhs_I)
  residual_O_upper <- residual_bound(lambda_O, rhs_O)
  reduced_residual_upper <- up(residual_O_upper + dot_bounds(D, residual_I_upper)$upper)
  multiplier_upper <- max(up(reduced_residual_upper / slack_lower))
  bound_O <- up(multiplier_upper * witness)
  bound_I <- up(residual_I_upper + dot_bounds(B, bound_O)$upper)
  bounds <- c(bound_I, bound_O)
  solution <- c(lambda_I, lambda_O)
  absolute_bound <- max(bounds)
  normwise_bound <- if (max(solution) > 0) up(absolute_bound / max(solution)) else Inf
  relative_bounds <- rep(Inf, length(solution))
  nonzero <- solution > 0
  relative_bounds[nonzero] <- up(bounds[nonzero] / solution[nonzero])

  list(schema = "wlv-eora-schur-original-error-bound/1",
    passed = is.finite(normwise_bound) && normwise_bound <= forward_error_budget,
    scope = "Original active lambda, including reconstructed SUT industries",
    assumptions = "Original A_II exactly zero; original B,C,D and l,lambda nonnegative; IEEE round-to-nearest BLAS; supplied floating-point inputs treated as exact",
    norm = "infinity relative to the reconstructed solution",
    forward_error_budget = forward_error_budget,
    original_normwise_forward_error_bound = normwise_bound,
    original_componentwise_forward_error_bound_max = max(relative_bounds),
    componentwise_within_budget = all(relative_bounds <= forward_error_budget),
    zero_solution_components = sum(!nonzero),
    original_absolute_error_bound_max = absolute_bound,
    original_residual_bound_max = max(residual_I_upper, residual_O_upper),
    witness_guarded_slack_min = min(slack_lower),
    witness_multiplier_upper = multiplier_upper,
    machine_epsilon = eps,
    original_rcond_gate_reclassified = FALSE,
    bound_I = bound_I, bound_O = bound_O)
}
