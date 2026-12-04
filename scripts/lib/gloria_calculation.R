# GLORIA 060 annual calculation. The production solver's policy is unchanged.
wlv_gloria_assert <- function(ok, message) {
  if (length(ok) != 1L || is.na(ok) || !ok) stop(message, call. = FALSE)
}

wlv_gloria_coordinate_check <- function(valid, labels, message) {
  invalid <- which(is.na(valid) | !valid)
  if (length(invalid)) stop(paste0(message, " [", length(invalid),
    " coordinate(s): ", paste(utils::head(labels[invalid], 8L), collapse = "; "),
    if (length(invalid) > 8L) "; ..." else "", "]"), call. = FALSE)
  invisible(TRUE)
}

wlv_gloria_metadata <- function(metadata) {
  wlv_gloria_assert(identical(metadata$schema, "wlv-gloria-prepared/1") &&
    identical(metadata$source, "GLORIA") && identical(metadata$version, "060") &&
    identical(metadata$currency, "USD") && length(metadata$year) == 1L &&
    is.finite(metadata$year) && metadata$year == as.integer(metadata$year),
    "Expected authenticated GLORIA 060 annual USD inputs.")
  wlv_gloria_assert(identical(metadata$binary$dtype, "float64") &&
    identical(metadata$binary$endian, "little") &&
    identical(metadata$binary$order, "column-major"), "Unsupported binary representation.")
  wlv_gloria_assert(isTRUE(metadata$accounting$passed),
    "The source IO-equivalent accounting must have passed before calculation.")
  invisible(TRUE)
}

wlv_gloria_align <- function(labour, nodes) {
  fields <- c("country", "sector", "people_total", "hours_total", "employees",
    "hours_employees", "compensation_empe", "labour_income_total", "labour_status")
  wlv_gloria_assert(all(fields %in% names(labour)) &&
    !anyNA(labour[c("country", "sector", "labour_status")]) &&
    all(nzchar(labour$labour_status)), "Incomplete labour fields or provenance status.")
  key <- function(x) paste(x$country, x$sector, sep = "\t")
  wlv_gloria_assert(!anyDuplicated(key(labour)) && setequal(key(labour), key(nodes)),
    "Labour keys must cover every country-sector coordinate exactly once.")
  labour <- labour[match(key(nodes), key(labour)), , drop = FALSE]
  rownames(labour) <- NULL
  frozen_equal <- function(a, b) length(a) == length(b) &&
    all((is.na(a) & is.na(b)) | (!is.na(a) & !is.na(b) & a == b))
  wlv_gloria_assert(frozen_equal(labour$people_total, nodes$people) &&
    frozen_equal(labour$compensation_empe, nodes$compensation_empe),
    "Labour overlay changed frozen GLORIA persons or employee compensation.")
  for (field in setdiff(fields, c("country", "sector", "labour_status"))) {
    if (all(is.na(labour[[field]]))) labour[[field]] <- as.numeric(labour[[field]])
    monetary <- field %in% c("compensation_empe", "labour_income_total")
    wlv_gloria_assert(is.numeric(labour[[field]]) &&
      all(is.na(labour[[field]]) | (is.finite(labour[[field]]) & (monetary | labour[[field]] >= 0))),
      paste("Invalid labour vector:", field))
  }
  wlv_gloria_assert(all(is.na(labour$employees) | is.na(labour$people_total) |
    labour$employees <= labour$people_total) &&
    all(is.na(labour$hours_employees) | is.na(labour$hours_total) |
      labour$hours_employees <= labour$hours_total), "Employee population exceeds all workers.")
  labour
}

wlv_gloria_cfc_policy <- function(cfc, depreciation, labels) {
  wlv_gloria_assert(depreciation %in% c("zero", "gfcf_positive_cfc"),
    "Unknown depreciation scenario.")
  wlv_gloria_coordinate_check(is.finite(cfc) & (depreciation == "zero" | cfc >= 0), labels,
    if (depreciation == "zero") "Unavailable source CFC; signed finite source accounts are required." else
      "Unavailable or negative source CFC; the declared allocation requires nonnegative CFC.")
  list(source_cfc = list(account = "K.1", representation = "reported_signed_flow",
      currency = "USD", signs_preserved = TRUE, negative_count = sum(cfc < 0),
      zero_count = sum(cfc == 0), negative_total_usd = sum(cfc[cfc < 0]),
      positive_total_usd = sum(cfc[cfc > 0]), total_usd = sum(cfc)),
    cfc_used = list(policy = depreciation, zero_flow = depreciation == "zero",
      source_account_used = depreciation != "zero",
      total_usd = if (depreciation == "zero") 0 else sum(cfc)))
}

# National supplier composition is an explicit approximation, not an observed
# asset/user matrix. Column totals are checked BEFORE the productive restriction.
# Keeping D as (national weights, user CFC) avoids a second full dense matrix.
wlv_gloria_capital <- function(Y, demands, nodes, depreciation, active) {
  wlv_gloria_assert(depreciation %in% c("zero", "gfcf_positive_cfc"),
    "Unknown depreciation scenario.")
  countries <- unique(nodes$country)
  columns <- which(demands$category == "gfcf")
  wlv_gloria_assert(length(columns) == length(countries) &&
    !anyDuplicated(demands$country[columns]) &&
    setequal(demands$country[columns], countries), "Invalid GFCF destination coordinates.")
  G <- Y[, columns[match(countries, demands$country[columns])], drop = FALSE]
  positive <- pmax(G, 0); positive_totals <- colSums(positive)
  user_country <- match(nodes$country, countries)
  cfc <- if (depreciation == "zero") rep(0, nrow(nodes)) else nodes$cfc
  needed <- vapply(countries, function(c) sum(cfc[nodes$country == c]) > 0, logical(1L))
  wlv_gloria_assert(all(positive_totals[needed] > 0),
    "A country with positive CFC has no positive GFCF supplier profile.")
  weights <- matrix(0, nrow(nodes), length(countries), dimnames = list(NULL, countries))
  has_profile <- positive_totals > 0
  weights[, has_profile] <- sweep(positive[, has_profile, drop = FALSE], 2L,
    positive_totals[has_profile], "/")
  allocated <- colSums(weights)[user_country] * cfc
  residual <- allocated - cfc
  wlv_gloria_assert(all(abs(residual) <= 1e-6 + 1e-12 * cfc),
    "CFC allocation failed to conserve user column totals.")
  # A scalar zero is the identical zero-flow operator without allocating an
  # additional full dense matrix in the main D=0 scenario.
  Dactive <- if (depreciation == "zero") 0 else
    sweep(weights[active, user_country[active], drop = FALSE], 2L, cfc[active], "*")
  list(weights = weights, Dactive = Dactive, allocated = allocated, cfc = cfc,
    audit = data.frame(country = countries, positive_gfcf_usd = positive_totals,
      excluded_disposals_usd = colSums(pmax(-G, 0)), negative_cells = colSums(G < 0),
      profile_status = ifelse(has_profile, "positive_profile", "unused_zero_cfc"),
      profile_use = if (depreciation == "zero") "not_used_zero_depreciation" else "cfc_allocation"),
    source_total_usd = sum(nodes$cfc), allocated_total_usd = sum(allocated),
    max_column_residual_usd = max(c(0, abs(residual))),
    active_user_cfc_usd = sum(cfc[active]), productive_flow_usd = sum(Dactive),
    excluded_supplier_cfc_usd = sum(cfc[active]) - sum(Dactive))
}

# A country/world rate is a ratio of sums with full scope coverage. Missing
# operands are never replaced by zero or silently dropped from the population.
wlv_gloria_income_rate <- function(hours, income, basket, population, selected) {
  selected <- as.logical(selected); idx <- which(selected)
  covered <- is.finite(hours) & hours >= 0 & is.finite(income) & income >= 0 &
    is.finite(basket) & basket >= 0 & is.finite(population) & population >= 0 &
    ((population > 0 & hours > 0) | (population == 0 & hours == 0 & income == 0))
  complete <- length(idx) > 0L && all(covered[idx])
  numerator <- if (complete) sum(hours[idx]) else NA_real_
  denominator <- if (complete) sum(income[idx] * basket[idx]) else NA_real_
  rate <- if (complete && denominator > 0) numerator / denominator - 1 else NA_real_
  list(rate = rate, hours = numerator, reproduction_hours = denominator,
    scope_nodes = length(idx), covered_nodes = sum(covered[idx]),
    coverage_complete = complete,
    status = if (!length(idx)) "empty_productive_scope" else if (!complete)
      "incomplete_coverage" else if (denominator <= 0) "nonpositive_reproduction" else "available")
}

wlv_gloria_calculate <- function(nodes, demands, Z, Y, labour, metadata, runtime, engine,
    depreciation = "gfcf_positive_cfc", mask = "productive_strict", progress = function(...) NULL) {
  wlv_gloria_metadata(metadata)
  required <- c("country", "sector", "x", "people", "productive_strict", "productive_broad",
    "compensation_empe", "cfc", "operating_surplus_net", "mixed_income_net", "value_added")
  wlv_gloria_assert(all(required %in% names(nodes)) &&
    all(c("country", "category") %in% names(demands)) &&
    mask %in% c("productive_strict", "productive_broad"), "Incomplete GLORIA axes or mask.")
  n <- nrow(nodes); countries <- unique(nodes$country)
  labels <- paste(nodes$country, nodes$sector, sep = " :: ")
  wlv_gloria_assert(n > 0 && !anyNA(nodes[c("country", "sector")]) &&
    !anyDuplicated(labels) && !any(grepl("[\r\n\t]", labels)) &&
    all(nodes$productive_strict %in% c(0, 1)) && all(nodes$productive_broad %in% c(0, 1)) &&
    all(nodes$productive_strict <= nodes$productive_broad), "Invalid node classification or labels.")
  wlv_gloria_assert(is.matrix(Z) && identical(dim(Z), c(n, n)) &&
    is.matrix(Y) && identical(dim(Y), c(n, nrow(demands))) &&
    all(is.finite(Z)) && all(is.finite(Y)), "Invalid original IO flows or dimensions.")
  wlv_gloria_coordinate_check(is.finite(nodes$x) & nodes$x >= 0, labels,
    "Unavailable or negative source gross output.")
  cfc_policy <- wlv_gloria_cfc_policy(nodes$cfc, depreciation, labels)
  wlv_gloria_assert(!anyNA(demands[c("country", "category")]) &&
    all(demands$country %in% countries) &&
    !anyDuplicated(paste(demands$country, demands$category, sep = "\t")),
    "Invalid final-demand coordinates.")
  labour <- wlv_gloria_align(labour, nodes)
  productive <- as.logical(nodes[[mask]]); zero <- nodes$x == 0; active <- productive & !zero
  wlv_gloria_assert(any(active), "No positive-output productive coordinates.")
  wlv_gloria_coordinate_check(!active | is.finite(labour$hours_total), labels,
    "Missing productive hours.")
  zero_inputs <- vapply(which(zero), function(j) any(Z[, j] != 0), logical(1L))
  valid_zero <- rep(TRUE, n)
  valid_zero[zero] <- !zero_inputs & (depreciation == "zero" | nodes$cfc[zero] == 0) &
    (!productive[zero] | (!is.na(labour$hours_total[zero]) & labour$hours_total[zero] == 0))
  wlv_gloria_coordinate_check(valid_zero, labels,
    "A zero-output coordinate has inputs, source CFC or productive direct hours.")
  progress("Allocating source CFC: ", sum(active), " active productive coordinates.")
  capital <- wlv_gloria_capital(Y, demands, nodes, depreciation, active)
  progress("Building the productive coefficient matrix.")
  productive_flows <- Z[active, active, drop = FALSE] + capital$Dactive
  A <- sweep(productive_flows, 2L, nodes$x[active], "/")
  capital$Dactive <- NULL
  dimnames(A) <- list(labels[active], labels[active])
  direct <- numeric(n); direct[active] <- labour$hours_total[active] / nodes$x[active]
  names(direct) <- labels
  progress("Native Leontief rcond, LU and certificate: dimension ", sum(active), ".")
  solution <- wlv_gloria_solve(A, productive_flows, direct, labour$hours_total, active,
    nodes$x, labels, runtime, method = paste("gloria-060", mask, depreciation, sep = "-"), year = metadata$year)
  lambda <- as.numeric(solution$lambda)
  wlv_gloria_assert(length(lambda) == n && all(is.finite(lambda)) && all(lambda >= 0),
    "Invalid native GLORIA labour-value solution.")
  residual <- lambda[active] - as.numeric(crossprod(A, lambda[active])) - direct[active]
  rm(A, productive_flows)
  progress("Native solver returned; calculating trade, baskets and income coverage.")
  trade_nodes <- nodes; trade_nodes$productive <- productive
  money <- engine$wlv_eora_destination_sum(Z, nodes$country, countries) +
    engine$wlv_eora_destination_sum(Y, demands$country, countries)
  trade <- engine$wlv_eora_trade(money, trade_nodes, lambda)
  hh <- which(demands$category == "household")
  wlv_gloria_assert(length(hh) == length(countries) &&
    setequal(demands$country[hh], countries), "Missing country HFCE basket.")
  H <- Y[, hh[match(countries, demands$country[hh])], drop = FALSE]
  wlv_gloria_assert(all(H >= 0), "Signed HFCE cannot define a nonnegative reproduction basket.")
  expenditure <- colSums(H)
  basket_price <- rep(NA_real_, length(countries)); positive_hh <- expenditure > 0
  basket_price[positive_hh] <- as.numeric(crossprod(lambda, H[, positive_hh, drop = FALSE])) /
    expenditure[positive_hh]
  baskets <- data.frame(country = countries, consumption_usd = expenditure,
    basket_hours_per_usd = basket_price, basket_status = ifelse(positive_hh, "available", "empty_hfce"))
  price <- basket_price[match(nodes$country, countries)]
  capital_price <- as.numeric(crossprod(lambda, capital$weights))
  result_nodes <- cbind(nodes, labour[, setdiff(names(labour), c("country", "sector", "compensation_empe")), drop = FALSE])
  result_nodes$productive <- as.integer(productive)
  result_nodes$active <- active; result_nodes$labour_requirement <- direct
  result_nodes$lambda_hours_per_usd <- lambda
  if (!is.null(solution$lambda_absolute_error_bound))
    result_nodes$lambda_absolute_error_bound <- solution$lambda_absolute_error_bound
  if (!is.null(solution$posteriori_witness)) result_nodes$posteriori_witness <- solution$posteriori_witness
  result_nodes$new_value_hours <- ifelse(productive, labour$hours_total, 0)
  result_nodes$gross_output_hours <- lambda * nodes$x
  result_nodes$cfc_allocated_usd <- capital$allocated
  result_nodes$depreciation_embodied_hours <- capital$cfc * capital_price[match(nodes$country, countries)]
  # Both income accounts are already net of CFC; do not subtract it twice.
  result_nodes$net_surplus_mixed_usd <- nodes$operating_surplus_net + nodes$mixed_income_net
  result_nodes$net_value_added_usd <- nodes$value_added - nodes$cfc
  result_nodes$capital_stock_usd <- rep(NA_real_, n)
  result_nodes$profit_rate <- rep(NA_real_, n)
  result_nodes$employee_reproduction_hours <- labour$compensation_empe * price
  result_nodes$all_worker_reproduction_hours <- labour$labour_income_total * price
  for (population in c("employee", "all_worker")) {
    hours <- if (population == "employee") labour$hours_employees else labour$hours_total
    income <- if (population == "employee") labour$compensation_empe else labour$labour_income_total
    count <- if (population == "employee") labour$employees else labour$people_total
    result_nodes[[paste0(population, "_surplus_rate")]] <- vapply(seq_len(n), function(i)
      wlv_gloria_income_rate(hours[i], income[i], price[i], count[i], productive[i])$rate, numeric(1L))
  }
  country_result <- data.frame(country = countries)
  for (field in names(trade$matrices)) {
    country_result[[paste0(field, "_out")]] <- rowSums(trade$matrices[[field]])
    country_result[[paste0(field, "_in")]] <- colSums(trade$matrices[[field]])
    country_result[[paste0(field, "_net")]] <- rowSums(trade$matrices[[field]]) - colSums(trade$matrices[[field]])
  }
  sum_complete <- function(value, idx) if (all(is.finite(value[idx]))) sum(value[idx]) else NA_real_
  for (field in c("hours_total", "hours_employees", "people_total", "employees", "new_value_hours",
      "gross_output_hours", "employee_reproduction_hours", "all_worker_reproduction_hours"))
    country_result[[field]] <- vapply(countries, function(c) sum_complete(result_nodes[[field]], nodes$country == c), numeric(1L))
  country_result$gross_output_usd <- vapply(countries, function(c) sum(nodes$x[nodes$country == c]), numeric(1L))
  country_result$cfc_source_usd <- vapply(countries, function(c) sum(nodes$cfc[nodes$country == c]), numeric(1L))
  country_result$capital_stock_usd <- NA_real_; country_result$profit_rate <- NA_real_
  coverage <- list()
  for (scope in c(countries, "WORLD")) for (population in c("employee", "all_worker")) {
    selected <- productive & (if (scope == "WORLD") rep(TRUE, n) else nodes$country == scope)
    employee <- population == "employee"
    rate <- wlv_gloria_income_rate(if (employee) labour$hours_employees else labour$hours_total,
      if (employee) labour$compensation_empe else labour$labour_income_total, price,
      if (employee) labour$employees else labour$people_total, selected)
    coverage[[length(coverage) + 1L]] <- data.frame(country = scope, population = population,
      scope = mask, as.data.frame(rate), stringsAsFactors = FALSE)
    if (scope != "WORLD") country_result[[paste0(population, "_surplus_rate")]][match(scope, countries)] <- rate$rate
  }
  rates <- do.call(rbind, coverage)
  net_world <- sum(country_result$transfers_productive_values_net)
  wlv_gloria_assert(abs(net_world) <= 1e-10 * sum(abs(country_result$transfers_productive_values_net)),
    "Productive international transfers do not conserve the world total.")
  list(nodes = result_nodes, countries = country_result, bilateral = trade$bilateral,
    detail = trade$detail, baskets = baskets, income_coverage = rates,
    capital_profile = capital$audit, diagnostics = solution$diagnostics, solution = solution,
    totals = list(schema = "wlv-gloria-annual/1", source = "GLORIA", version = "060", year = metadata$year,
      currency = "USD", labour_unit = "hour", complex_labour_multiplier = 1,
      mask = mask, depreciation = depreciation, active_nodes = sum(active), productive_nodes = sum(productive),
      beta_hours_per_usd = trade$beta, trade_numerator_hours = trade$numerator,
      trade_denominator_usd = trade$denominator, net_transfer_world_hours = net_world,
      equation_max_residual = max(abs(residual)), max_sales_residual_usd = max(abs(nodes$x - rowSums(Z) - rowSums(Y))),
      cfc_source_total_usd = capital$source_total_usd, cfc_allocated_total_usd = capital$allocated_total_usd,
      source_cfc = cfc_policy$source_cfc, cfc_used = cfc_policy$cfc_used,
      cfc_max_column_residual_usd = capital$max_column_residual_usd,
      cfc_active_users_usd = capital$active_user_cfc_usd,
      productive_depreciation_flow_usd = capital$productive_flow_usd,
      productive_user_cfc_excluded_supplier_usd = capital$excluded_supplier_cfc_usd,
      new_value_hours = sum(result_nodes$new_value_hours),
      employee_surplus_rate = rates$rate[rates$country == "WORLD" & rates$population == "employee"],
      all_worker_surplus_rate = rates$rate[rates$country == "WORLD" & rates$population == "all_worker"],
      income_rate_scope = mask, source_flows_preserved = TRUE, numerical_policy_unchanged = TRUE,
      numerical_acceptance = solution$numerical_acceptance,
      capital_stock_available = FALSE, capital_stock_usd = NA_real_, profit_rate = NA_real_,
      unavailable_outputs = c("capital_stock", "profit_rate"),
      capital_policy = if (depreciation == "zero")
        "D=0; reported signed K.1 source account preserved for accounting and audit only; no source CFC enters the coefficient matrix; GFCF profile unused; capital stock unavailable" else
        "Reported nonnegative source CFC allocated by positive current national GFCF composition; all user column totals conserved before productive supplier/user restriction; signed source Y unchanged",
      reproduction_policy = "HFCE composition shared within each country; employee and all-worker rates use population-compatible hours/income and complete productive scope coverage",
      net_income_policy = "B.2n and B.3n are already net; no second CFC subtraction; labour-income overlay is not additional value added"))
}
