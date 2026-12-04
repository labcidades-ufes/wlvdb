#!/usr/bin/env Rscript
# Annual EORA calculation with the production Leontief solver. Employment is
# retained in its source unit; it is never renamed or converted into hours.
# Full tables keep native coordinates, including mixed industry/commodity nodes.

wlv_eora_sha <- function(path) {
  stream <- file(path, "rb"); on.exit(close(stream))
  unname(unclass(as.character(openssl::sha256(stream))))
}

wlv_eora_assert <- function(ok, message) {
  if (length(ok) != 1L || is.na(ok) || !ok) stop(message, call. = FALSE)
}

wlv_eora_compare <- function(actual, expected, name, atol = .02, rtol = 1e-10) {
  wlv_eora_assert(length(actual) == length(expected) &&
    all(is.finite(actual)) && all(is.finite(expected)), paste("Invalid reconciliation:", name))
  error <- abs(actual - expected)
  tolerance <- atol + rtol * pmax(abs(actual), abs(expected))
  wlv_eora_assert(all(error <= tolerance), paste("Reconciliation failed:", name))
  data.frame(check = name, cells = length(actual), max_absolute_error = max(c(0, error)),
    absolute_tolerance = atol, relative_tolerance = rtol, stringsAsFactors = FALSE)
}

# Summing a destination country at a time avoids materializing t(Z), M, values,
# transfers or IO filters. Signed published flows remain signed throughout.
wlv_eora_destination_sum <- function(value, destination, countries) {
  wlv_eora_assert(is.matrix(value) && ncol(value) == length(destination) &&
    !anyNA(destination) && all(destination %in% countries), "Invalid destination matrix.")
  answer <- matrix(0, nrow(value), length(countries), dimnames = list(NULL, countries))
  for (j in seq_along(countries)) {
    columns <- which(destination == countries[[j]])
    if (length(columns)) answer[, j] <- rowSums(value[, columns, drop = FALSE])
  }
  answer
}

wlv_eora_trade <- function(money, nodes, lambda) {
  countries <- unique(nodes$country)
  wlv_eora_assert(identical(colnames(money), countries) && nrow(money) == nrow(nodes) &&
    length(lambda) == nrow(nodes) && all(is.finite(money)) && all(is.finite(lambda)),
    "Invalid compact trade inputs.")
  productive <- as.logical(nodes$productive)
  for (j in seq_along(countries)) money[nodes$country == countries[[j]], j] <- 0
  embodied <- money * lambda
  denominator <- sum(money * productive)
  numerator <- sum(embodied)
  # Exactly the native kernel's scale: all international embodied labour in
  # the numerator, productive supplying-node monetary exports in denominator.
  # Zero/negative denominators have no finite positive economic normalization.
  wlv_eora_assert(is.finite(denominator) && denominator > 0 &&
    is.finite(numerator) && numerator > 0, "International trade cannot define a positive beta.")
  beta <- numerator / denominator
  wlv_eora_assert(is.finite(beta) && beta > 0, "Invalid international beta.")
  transfers <- beta * money - embodied
  reduce <- function(value) rowsum(value, nodes$country, reorder = FALSE)[countries, countries, drop = FALSE]
  matrices <- list(exports_mp = reduce(money), exports_productive_mp = reduce(money * productive),
    exports_values = reduce(embodied), transfers_values = reduce(transfers),
    transfers_productive_values = reduce(transfers * productive),
    transfers_dp = reduce(transfers / beta), transfers_productive_dp = reduce(transfers * productive / beta))
  bilateral <- expand.grid(country = countries, partner = countries, stringsAsFactors = FALSE)
  for (name in names(matrices)) bilateral[[name]] <- as.numeric(matrices[[name]])
  detail <- data.frame(country = rep(nodes$country, times = length(countries)),
    partner = rep(countries, each = nrow(nodes)), sector = rep(nodes$sector, times = length(countries)),
    productive = rep(productive, times = length(countries)), exports_currency = as.numeric(money),
    embodied_labour = as.numeric(embodied), transfer_labour = as.numeric(transfers),
    transfer_currency = as.numeric(transfers / beta), stringsAsFactors = FALSE)
  list(beta = beta, numerator = numerator, denominator = denominator, matrices = matrices,
    bilateral = bilateral, detail = detail, money = money, embodied = embodied, transfers = transfers)
}

# Exact SUT Schur elimination. Direct labour is carried by the industries;
# commodities with zero direct labour remain in the retained productive system.
# The native certificate applies to retained lambda_O, and the full original
# equations are checked independently after reconstructing lambda_I.
wlv_eora_solve_native <- function(Z, nodes, metadata, runtime) {
  productive <- as.logical(nodes$productive)
  active <- which(productive & nodes$x > 0)
  labels <- paste(nodes$country, nodes$sector, sep = " :: ")
  A <- sweep(Z[active, active, drop = FALSE], 2L, nodes$x[active], "/")
  dimnames(A) <- list(labels[active], labels[active])
  labour_requirement <- numeric(nrow(nodes))
  labour_requirement[active] <- nodes$labour[active] / nodes$x[active]
  names(labour_requirement) <- labels
  method <- paste(metadata$source, metadata$version, "employment-zero-depreciation", sep = "-")
  types <- split(nodes$entity, nodes$country)
  sut_countries <- names(types)[vapply(types, function(z)
    all(c("Industries", "Commodities") %in% z), logical(1L))]
  I <- which(nodes$country[active] %in% sut_countries & nodes$entity[active] == "Industries")
  O <- setdiff(seq_along(active), I)
  if (!length(I)) {
    solution <- runtime$wlv_solve_leontief(A, labour_requirement,
      productive = productive & nodes$x > 0, gross_output = stats::setNames(nodes$x, labels),
      method = method, year = metadata$year)
    solution$representation <- list(name = "native_productive", certified_variable = "lambda",
      certified_unit = paste0(metadata$labour_unit, "/USD"), source_nodes = nrow(nodes),
      source_active_nodes = length(active), eliminated_nodes = 0L, numerical_policy_unchanged = TRUE)
  } else {
    # Convergence of a signed Schur complement does not establish convergence
    # of the original signed operator: cancellation can hide unstable modes.
    wlv_eora_assert(all(A >= 0),
      "Signed original SUT coefficients lack an original-system convergence and forward-error certificate.")
    wlv_eora_assert(length(O) > 0L && all(A[I, I, drop = FALSE] == 0),
      "Exact SUT Schur representation requires a structurally zero industry-industry block.")
    D <- A[I, O, drop = FALSE]
    B <- A[O, I, drop = FALSE]
    effective_A <- A[O, O, drop = FALSE] + B %*% D
    effective_l <- labour_requirement[active[O]] + as.numeric(crossprod(D, labour_requirement[active[I]]))
    dimnames(effective_A) <- list(labels[active[O]], labels[active[O]])
    solution <- runtime$wlv_solve_leontief(effective_A, stats::setNames(effective_l, labels[active[O]]),
      gross_output = stats::setNames(nodes$x[active[O]], labels[active[O]]),
      method = paste0(method, "-exact-sut-schur"), year = metadata$year)
    lambda_O <- as.numeric(solution$lambda)
    lambda_active <- numeric(length(active))
    lambda_active[O] <- lambda_O
    lambda_active[I] <- labour_requirement[active[I]] + as.numeric(crossprod(B, lambda_O))
    solution$lambda <- stats::setNames(numeric(nrow(nodes)), labels)
    solution$lambda[active] <- lambda_active
    original_system <- t(diag(length(active)) - A)
    original_rcond <- rcond(original_system, norm = "I")
    original_diagnostics <- runtime$wlv_leontief_diagnose_solution(original_system,
      lambda_active, labour_requirement[active], rcond_value = original_rcond)
    residual <- original_diagnostics$residual
    componentwise <- original_diagnostics$berr_componentwise
    normwise <- original_diagnostics$eta_normwise
    original_policy <- runtime$wlv_leontief_policy(length(active))
    sensitivity <- original_diagnostics$sensitivity_estimate
    wlv_eora_assert(all(is.finite(c(componentwise, sensitivity))) &&
      componentwise <= original_policy$max_backward_error && sensitivity <= original_policy$forward_error_budget,
      "Reconstructed SUT lambda fails the original-equation residual/sensitivity audit.")
    solution$representation <- list(name = "exact_sut_schur", certified_variable = "lambda_O on retained productive coordinates",
      certified_unit = paste0(metadata$labour_unit, "/USD on retained coordinates"),
      source_nodes = nrow(nodes), source_active_nodes = length(active), retained_nodes = length(O),
      eliminated_nodes = length(I), industry_industry_nonzero_cells = 0L,
      transformation = "A_eff=A_OO+A_OI*A_IO; l_eff=l_O+t(A_IO)*l_I; lambda_I=l_I+t(A_OI)*lambda_O",
      numerical_policy_unchanged = TRUE,
      original_rcond = original_rcond, original_rcond_min = original_policy$rcond_min,
      original_rcond_gate_passed = original_rcond >= original_policy$rcond_min,
      original_absolute_residual_max = max(abs(residual)), original_componentwise_backward_error = componentwise,
      original_componentwise_limit = original_policy$max_backward_error,
      original_normwise_backward_error = normwise, original_residual_over_rcond = sensitivity,
      original_sensitivity_interpretation = "A posteriori normwise sensitivity estimate in original lambda coordinates, not the native reduced-system forward-error certificate",
      original_forward_error_budget = original_policy$forward_error_budget,
      reconstructed_lambda_fingerprint = runtime$wlv_lambda_fingerprint(solution$lambda, labels),
      certificate_note = "Native numerical certificate describes the reduced system and lambda_O; original rcond is reported separately and is not claimed to pass its gate")
    wlv_eora_assert(all(lambda_active >= 0), "Original Schur certificate requires nonnegative reconstructed lambda.")
    # The extra witness solve does not certify itself: the guarded helper
    # checks its positive slack using ORIGINAL blocks, including the two
    # products hidden by the rounded effective coefficient matrix.
    witness <- as.numeric(solve(t(diag(length(O)) - effective_A), rep(1, length(O))))
    original_certificate <- runtime$wlv_eora_schur_certificate(B, A[O, O, drop = FALSE], D,
      labour_requirement[active[I]], labour_requirement[active[O]],
      lambda_active[I], lambda_active[O], witness,
      forward_error_budget = original_policy$forward_error_budget)
    wlv_eora_assert(isTRUE(original_certificate$passed),
      "Guarded Schur error bound for original lambda exceeds the unchanged forward-error budget.")
    solution$lambda_absolute_error_bound <- numeric(nrow(nodes))
    solution$lambda_absolute_error_bound[active[I]] <- original_certificate$bound_I
    solution$lambda_absolute_error_bound[active[O]] <- original_certificate$bound_O
    original_certificate$bound_I <- NULL
    original_certificate$bound_O <- NULL
    solution$representation$original_forward_certificate <- original_certificate
  }
  solution$labour_requirement <- labour_requirement
  solution
}

# Only a reproduced native conditioning rejection enables the independent
# original-coordinate proof. Other native errors remain errors.
wlv_eora_solve <- function(Z, nodes, metadata, runtime) {
  tryCatch(wlv_eora_solve_native(Z, nodes, metadata, runtime), error = function(error) {
    reason <- conditionMessage(error)
    if (!grepl("^Leontief system is numerically near-singular", reason)) stop(error)
    runtime$wlv_eora_solve_posteriori(Z, nodes, metadata, runtime, reason)
  })
}

wlv_eora_calculate <- function(nodes, demands, Z, Y, metadata, runtime) {
  required <- c("country", "sector", "entity", "label", "x", "labour", "productive", "cfc", "compensation")
  wlv_eora_assert(all(required %in% names(nodes)) && all(c("country", "category") %in% names(demands)),
    "Incomplete EORA input schema.")
  wlv_eora_assert(identical(metadata$currency, "USD") &&
    metadata$labour_basis %in% c("employment_fte", "employment_persons") &&
    metadata$labour_unit %in% c("FTE", "person"), "Explicit USD and source employment units are required.")
  wlv_eora_assert((metadata$labour_basis == "employment_fte") == (metadata$labour_unit == "FTE"),
    "Employment basis disagrees with its unit.")
  wlv_eora_assert(!identical(metadata$classification_status, "pending"), "Productive classification is pending.")
  labels <- paste(nodes$country, nodes$sector, sep = " :: ")
  countries <- unique(nodes$country)
  n <- nrow(nodes)
  wlv_eora_assert(n > 0L && !anyNA(nodes[, required[1:4]]) &&
    all(nzchar(nodes$country)) && all(nzchar(nodes$sector)) && !anyDuplicated(labels) &&
    !any(grepl("[\r\n\t]", labels)), "Native node coordinates must be complete and unique.")
  wlv_eora_assert(!anyNA(nodes$productive) && all(nodes$productive %in% c(0, 1)) &&
    any(nodes$productive == 1), "A complete binary productive classification is required.")
  # An excluded node never enters A or labour/x. Its signed output and sales
  # remain in observed monetary aggregates, with lambda fixed to zero by the
  # pre-existing productive boundary. Negative productive output is invalid.
  wlv_eora_assert(all(is.finite(nodes$x)) && all(nodes$x[nodes$productive == 1] >= 0) &&
    all(is.finite(nodes$labour)) && all(nodes$labour >= 0), "Invalid output or employment observations.")
  wlv_eora_assert(all(is.finite(nodes$cfc) | is.na(nodes$cfc)) &&
    all(is.finite(nodes$compensation) | is.na(nodes$compensation)), "Invalid optional monetary observations.")
  wlv_eora_assert(identical(dim(Z), c(n, n)) && identical(dim(Y), c(n, nrow(demands))) &&
    all(is.finite(Z)) && all(is.finite(Y)), "Invalid annual monetary matrices.")
  demand_countries <- unique(demands$country)
  wlv_eora_assert(!anyNA(demands[, c("country", "category")]) &&
    all(demand_countries %in% countries) && all(setdiff(countries, demand_countries) %in% "ROW"),
    "Final demand countries do not match native countries; only ROW may lack demand.")
  zero <- nodes$x == 0
  wlv_eora_assert(all(Z[, zero, drop = FALSE] == 0) && all(nodes$labour[zero] == 0),
    "Zero output requires zero intermediate input columns and zero employment.")
  sales <- rowSums(Z) + rowSums(Y)
  checks <- list(wlv_eora_compare(sales, nodes$x, "source_output_identity", atol = 20, rtol = 1e-7))
  productive <- as.logical(nodes$productive)
  active <- productive & !zero
  wlv_eora_assert(any(active), "No productive node with positive output.")
  method <- paste(metadata$source, metadata$version, "employment-zero-depreciation", sep = "-")
  solution <- wlv_eora_solve(Z, nodes, metadata, runtime)
  labour_requirement <- solution$labour_requirement
  lambda <- as.numeric(solution$lambda)
  money <- wlv_eora_destination_sum(Z, nodes$country, countries) +
    wlv_eora_destination_sum(Y, demands$country, countries)
  trade <- wlv_eora_trade(money, nodes, lambda)
  new_value <- nodes$labour * productive
  output_labour <- nodes$x * lambda
  # Household baskets are ancillary. A country without a valid nonnegative
  # household basket remains unavailable; observed signed demand is not edited.
  hh_category <- if (is.null(metadata$household_category)) "household" else metadata$household_category
  basket <- do.call(rbind, lapply(countries, function(country) {
    columns <- which(demands$country == country & demands$category == hh_category)
    consumption <- if (length(columns)) rowSums(Y[, columns, drop = FALSE]) else rep(NA_real_, n)
    status <- if (!length(columns)) "missing_household_demand" else if (any(consumption < 0))
      "signed_household_demand" else if (sum(consumption) <= 0) "nonpositive_household_total" else "available"
    total <- sum(consumption)
    value <- if (status == "available") sum(lambda * consumption / total) else NA_real_
    data.frame(country = country, status = status, consumption_currency = total,
      basket_lambda = value, stringsAsFactors = FALSE)
  }))
  reproduction <- nodes$compensation * basket$basket_lambda[match(nodes$country, basket$country)]
  nodes$labour_requirement <- as.numeric(labour_requirement)
  nodes$lambda <- lambda
  if (!is.null(solution$lambda_absolute_error_bound))
    nodes$lambda_absolute_error_bound <- solution$lambda_absolute_error_bound
  if (!is.null(solution$posteriori_witness)) nodes$posteriori_witness <- solution$posteriori_witness
  nodes$new_value <- new_value
  nodes$gross_output_labour <- output_labour
  nodes$labour_force_value_empe <- reproduction
  nodes$exports_currency <- rowSums(trade$money)
  nodes$exports_labour <- rowSums(trade$embodied)
  nodes$transfer_out_labour <- rowSums(trade$transfers)
  nodes$productive_transfer_out_labour <- nodes$transfer_out_labour * productive
  mats <- trade$matrices
  country_rows <- do.call(rbind, lapply(seq_along(countries), function(i) {
    country <- countries[[i]]; selected <- nodes$country == country
    xp <- sum(mats$exports_productive_mp[i, ]); ip <- sum(mats$exports_productive_mp[, i])
    xv <- sum(mats$exports_values[i, ]); iv <- sum(mats$exports_values[, i])
    tp <- sum(mats$transfers_productive_values[i, ]) - sum(mats$transfers_productive_values[, i])
    net <- sum(mats$transfers_values[i, ]) - sum(mats$transfers_values[, i])
    data.frame(country = country, labour = sum(nodes$labour[selected]),
      new_value = sum(new_value[selected]), gross_output_augmented_currency = sum(nodes$x[selected]),
      gross_output_augmented_labour = sum(output_labour[selected]), compensation = sum(nodes$compensation[selected]),
      cfc_observed = sum(nodes$cfc[selected]), labour_force_value_empe = sum(reproduction[selected]),
      exports_currency = sum(mats$exports_mp[i, ]), imports_currency = sum(mats$exports_mp[, i]),
      productive_exports_currency = xp, productive_imports_currency = ip,
      exports_labour = xv, imports_labour = iv, productive_net_transfer_labour = tp,
      total_net_transfer_labour = net, transfer_over_new_value =
        if (sum(new_value[selected]) > 0) tp / sum(new_value[selected]) else NA_real_, stringsAsFactors = FALSE)
  }))
  checks[[length(checks) + 1L]] <- wlv_eora_compare(country_rows$productive_net_transfer_labour,
    trade$beta * (country_rows$productive_exports_currency - country_rows$productive_imports_currency) -
      (country_rows$exports_labour - country_rows$imports_labour), "country_transfer_formula")
  for (column in c("productive_net_transfer_labour", "total_net_transfer_labour")) {
    value <- country_rows[[column]]
    checks[[length(checks) + 1L]] <- wlv_eora_compare(sum(value) / max(1, sum(abs(value))), 0,
      paste0("world_net_cancellation/", column), atol = 1e-10, rtol = 0)
  }
  productive_flow <- mats$transfers_productive_values
  checks[[length(checks) + 1L]] <- wlv_eora_compare(sum(productive_flow) / max(1, sum(abs(productive_flow))),
    0, "world_productive_flow_cancellation", atol = 1e-10, rtol = 0)
  totals <- list(schema = "wlv-eora-annual/1", method = method, source = metadata$source,
    version = metadata$version, year = metadata$year, currency = "USD", labour_basis = metadata$labour_basis,
    labour_unit = metadata$labour_unit, labour_multiplier = 1, depreciation = "zero",
    capital_stock_available = FALSE, productive_nodes = sum(productive), active_nodes = sum(active),
    negative_output_excluded_nodes = sum(nodes$x < 0 & !productive),
    zero_output_nodes = sum(zero), zero_output_with_signed_sales = sum(zero & (rowSums(abs(Z)) + rowSums(abs(Y)) > 0)),
    n_nodes = n, n_countries = length(countries), n_demands = nrow(demands),
    labour = sum(nodes$labour), new_value = sum(new_value), gross_output_augmented_currency = sum(nodes$x),
    gross_output_augmented_labour = sum(output_labour), trade_scale = trade$beta,
    gross_output_scope = "Sum of native coordinates; mixed SUT industry and commodity output is augmented, not unduplicated economic gross output",
    beta_numerator = trade$numerator, beta_denominator = trade$denominator,
    beta_policy = "All international embodied labour / monetary exports of productive supplying nodes; signed flows retained; positive finite numerator and denominator required",
    net_transfer_world = sum(country_rows$productive_net_transfer_labour),
    max_sales_residual_usd = max(abs(sales - nodes$x)), signed_intermediate_cells = sum(Z < 0),
    signed_final_demand_cells = sum(Y < 0), valid_household_baskets = sum(basket$status == "available"),
    unavailable_outputs = c("hours_worked", "capital_stock", "profit_rate"),
    note = "Employment-based annual value calculation with explicit zero depreciation; source FTE or persons retained, without imputed hours or capital stock",
    native_functions = if (grepl("posteriori", solution$representation$name))
      "wlv_solve_leontief attempted; candidate from wlv_leontief_factor_solve; proof from wlv_eora_schur_certificate"
      else "wlv_solve_leontief", solver_representation = solution$representation,
    input_metadata = metadata)
  list(nodes = nodes, countries = country_rows, bilateral = trade$bilateral, detail = trade$detail,
    baskets = basket, diagnostics = solution$diagnostics, reconciliation = do.call(rbind, checks), totals = totals)
}

wlv_eora_run <- function(input, output, campaign, root, code_root = root) {
  started <- proc.time()[["elapsed"]]
  campaign <- normalizePath(campaign, winslash = "/", mustWork = TRUE)
  root <- normalizePath(root, winslash = "/", mustWork = TRUE)
  record <- jsonlite::fromJSON(file.path(campaign, ".campaign.json"))
  wlv_eora_assert(tolower(dirname(campaign)) == tolower(file.path(root, "temp")) &&
    basename(campaign) != "054" && record$schema == "wlv-campaign/1" &&
    record$id == basename(campaign) && record$status == "active", "An active current-repository campaign is required.")
  inside <- function(path, exists = TRUE) {
    path <- normalizePath(path, winslash = "/", mustWork = exists)
    wlv_eora_assert(startsWith(tolower(path), paste0(tolower(campaign), "/")), "Path escapes campaign.")
    path
  }
  code_root <- normalizePath(code_root, winslash = "/", mustWork = TRUE)
  if (tolower(code_root) != tolower(root)) code_root <- inside(code_root)
  code_file <- function(paths) vapply(paths, function(path)
    file.path(if (path %in% c("scripts/run_eora_year.R", "scripts/lib/eora_posteriori.R")) code_root else root, path), character(1L))
  input <- inside(input)
  output <- inside(output, FALSE)
  wlv_eora_assert(startsWith(tolower(normalizePath(tempdir(), winslash = "/")),
    paste0(tolower(campaign), "/scratch/")), "TEMP/TMP/TMPDIR must point to campaign scratch.")
  dir.create(output, recursive = TRUE, showWarnings = FALSE)
  output <- inside(output)
  wlv_eora_assert(!file.exists(file.path(output, "annual-native-receipt.json")), "Completed output must be verified or retired before rerunning.")
  metadata_path <- file.path(input, "metadata.json")
  # Accept either filenames or importer field keys in the hash manifest.
  metadata <- jsonlite::fromJSON(metadata_path)
  filenames <- c("Z.bin", "Y.bin", "nodes.csv", "demands.csv", "metadata.json")
  input_hashes <- stats::setNames(vapply(file.path(input, filenames), wlv_eora_sha, character(1L)), filenames)
  for (name in filenames[filenames != "metadata.json"]) {
    entry <- metadata$files[[name]]
    if (is.null(entry)) {
      candidates <- Filter(function(value) is.list(value) && identical(value$path, name), metadata$files)
      wlv_eora_assert(length(candidates) == 1L, paste("Missing authenticated input:", name))
      entry <- candidates[[1L]]
    }
    wlv_eora_assert(identical(tolower(entry$sha256), input_hashes[[name]]), paste("Input hash mismatch:", name))
  }
  bootstrap <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/runtime_bootstrap.R"), envir = bootstrap)
  code_paths <- c("scripts/run_eora_year.R", "scripts/lib/eora_schur_certificate.R", "scripts/lib/eora_posteriori.R",
    "scripts/runtime_bootstrap.R", bootstrap$wlv_runtime_definition_manifest())
  code_hashes <- stats::setNames(vapply(code_file(code_paths), wlv_eora_sha, character(1L)), code_paths)
  runtime <- as.list(bootstrap$wlv_load_runtime(root))
  certificate_services <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/lib/eora_schur_certificate.R"), envir = certificate_services)
  runtime$wlv_eora_schur_certificate <- certificate_services$wlv_eora_schur_certificate
  sys.source(code_file("scripts/lib/eora_posteriori.R"), envir = certificate_services)
  runtime$wlv_eora_solve_posteriori <- certificate_services$wlv_eora_solve_posteriori
  nodes <- utils::read.csv(file.path(input, "nodes.csv"), stringsAsFactors = FALSE, check.names = FALSE, encoding = "UTF-8")
  demands <- utils::read.csv(file.path(input, "demands.csv"), stringsAsFactors = FALSE, check.names = FALSE, encoding = "UTF-8")
  read_matrix <- function(name, nr, nc) {
    path <- file.path(input, name)
    wlv_eora_assert(file.info(path)$size == as.double(nr) * nc * 8, paste("Binary dimensions disagree:", name))
    stream <- file(path, "rb"); on.exit(close(stream))
    matrix(readBin(stream, "double", n = as.double(nr) * nc, size = 8L, endian = "little"), nr, nc)
  }
  message("Reading EORA ", metadata$year, ": ", nrow(nodes), " native coordinates.")
  Z <- read_matrix("Z.bin", nrow(nodes), nrow(nodes))
  Y <- read_matrix("Y.bin", nrow(nodes), nrow(demands))
  result <- tryCatch(wlv_eora_calculate(nodes, demands, Z, Y, metadata, runtime), error = function(error) {
    rejection <- list(schema = "wlv-eora-calculation-rejection/1", source = metadata$source, year = metadata$year,
      accepted = FALSE, reason = conditionMessage(error), inputs = as.list(input_hashes), code_sha256 = as.list(code_hashes))
    if (inherits(error, "eora_posteriori_rejection")) rejection$proof <- error$proof
    jsonlite::write_json(rejection, file.path(output, "numerical-rejection.json"), auto_unbox = TRUE,
      pretty = TRUE, digits = 17, na = "null")
    stop(error)
  })
  rm(Z, Y); gc()
  write_csv <- function(value, name) {
    path <- file.path(output, name)
    utils::write.csv(value, path, row.names = FALSE, na = "", fileEncoding = "UTF-8")
    character_columns <- vapply(value, is.character, logical(1L))
    classes <- ifelse(character_columns, "character", NA_character_)
    back <- utils::read.csv(path, stringsAsFactors = FALSE, check.names = FALSE, encoding = "UTF-8", colClasses = classes)
    for (column in names(value)[character_columns]) {
      wlv_eora_assert(identical(value[[column]], back[[column]]), paste("UTF-8 round trip failed:", name, column))
    }
  }
  for (name in c("nodes", "countries", "bilateral", "baskets", "diagnostics", "reconciliation"))
    write_csv(result[[name]], paste0(name, ".csv"))
  fst::write_fst(result$detail, file.path(output, "trade-detail.fst"), compress = 50)
  wlv_eora_assert(identical(fst::read_fst(file.path(output, "trade-detail.fst")), result$detail), "Trade detail round trip failed.")
  result$totals$elapsed_seconds <- proc.time()[["elapsed"]] - started
  result$totals$code_sha256 <- as.list(code_hashes)
  result$totals$runtime <- utils::capture.output(utils::sessionInfo())
  jsonlite::write_json(result$totals, file.path(output, "totals.json"), auto_unbox = TRUE, pretty = TRUE, digits = 17, na = "null")
  wlv_eora_assert(identical(unname(vapply(file.path(input, filenames), wlv_eora_sha, character(1L))),
    unname(input_hashes)), "Input changed during calculation.")
  wlv_eora_assert(identical(unname(vapply(code_file(code_paths), wlv_eora_sha, character(1L))),
    unname(code_hashes)), "Runtime code changed during calculation.")
  output_names <- c(paste0(c("nodes", "countries", "bilateral", "baskets", "diagnostics", "reconciliation"), ".csv"),
    "trade-detail.fst", "totals.json")
  output_hashes <- stats::setNames(vapply(file.path(output, output_names), wlv_eora_sha, character(1L)), output_names)
  receipt <- list(schema = "wlv-eora-annual-completion/1", completed_utc = format(Sys.time(), tz = "UTC", usetz = TRUE),
    source = metadata$source, version = metadata$version, year = metadata$year,
    inputs = as.list(input_hashes), code_sha256 = as.list(code_hashes), files = as.list(output_hashes),
    labour_unit = metadata$labour_unit, depreciation = "zero", exact_fst_round_trip = TRUE,
    acceptance_certificate = result$totals$solver_representation$name,
    native_numerical_certificate_passed = !grepl("posteriori", result$totals$solver_representation$name))
  jsonlite::write_json(receipt, file.path(output, "annual-native-receipt.json"), auto_unbox = TRUE, pretty = TRUE)
  message("Completed EORA ", metadata$year, "; beta=", format(result$totals$trade_scale, digits = 12),
    "; elapsed ", round(result$totals$elapsed_seconds, 2), " seconds.")
  invisible(receipt)
}

if (sys.nframe() == 0L) {
  args <- commandArgs(trailingOnly = TRUE)
  if (!length(args) || length(args) %% 2L) stop("Use --input DIR --output DIR.")
  options <- stats::setNames(as.list(args[seq.int(2L, length(args), 2L)]), sub("^--", "", args[seq.int(1L, length(args), 2L)]))
  if (!setequal(names(options), c("input", "output"))) stop("Use --input DIR --output DIR.")
  script <- sub("^--file=", "", grep("^--file=", commandArgs(), value = TRUE)[[1L]])
  root <- normalizePath(file.path(dirname(script), ".."), winslash = "/", mustWork = TRUE)
  Sys.setenv(RENV_PROJECT = root)
  source(file.path(root, "renv/activate.R"), local = TRUE)
  if (.Platform$OS.type == "windows" && !isTRUE(l10n_info()[["UTF-8"]])) suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
  if (!isTRUE(l10n_info()[["UTF-8"]])) stop("UTF-8 locale is required.")
  wlv_eora_run(options$input, options$output, Sys.getenv("WLV_CAMPAIGN_ROOT"), root)
}
