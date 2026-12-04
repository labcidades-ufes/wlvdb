#!/usr/bin/env Rscript
# Export only completed, authenticated native GLORIA runs; no source is acquired here.
wlv_gloria_panel_sha <- function(path) {
  stream <- file(path, "rb"); on.exit(close(stream))
  unname(unclass(as.character(openssl::sha256(stream))))
}
wlv_gloria_panel_assert <- function(ok, label) if (!isTRUE(ok)) stop(label, call. = FALSE)
wlv_gloria_panel_sum <- function(x) if (length(x) && all(is.finite(x))) sum(x) else NA_real_
wlv_gloria_panel_ratio <- function(x, y) ifelse(is.finite(x) & is.finite(y) & y > 0, x / y, NA_real_)
wlv_gloria_panel_csv <- function(path, classes = NULL, root = getwd()) {
  reader <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/run_gloria_year.R"), reader)
  reader$wlv_gloria_read_csv(path, classes)
}
wlv_gloria_panel_write_csv <- function(value, path, root = getwd()) {
  writer <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/run_gloria_year.R"), writer)
  writer$wlv_gloria_write_csv(value, path)
}
wlv_gloria_panel_detail <- function(detail) {
  for (pair in list(c("embodied_labour", "embodied_hours"), c("transfer_labour", "transfer_hours"))) {
    if (pair[1L] %in% names(detail)) {
      if (pair[2L] %in% names(detail)) wlv_gloria_panel_assert(identical(detail[[pair[1L]]], detail[[pair[2L]]]), "Conflicting trade labour aliases")
      else names(detail)[names(detail) == pair[1L]] <- pair[2L]
    }
  }
  wlv_gloria_panel_assert(all(c("country", "partner", "sector", "productive", "exports_currency", "embodied_hours", "transfer_hours", "transfer_currency") %in% names(detail)), "Missing native trade fields")
  detail
}

wlv_gloria_panel_international_detail <- function(detail) {
  detail <- wlv_gloria_panel_detail(detail)
  wlv_gloria_panel_assert(!anyNA(detail[c("country", "partner")]), "Missing trade pair identity")
  domestic <- detail$country == detail$partner
  flows <- c("exports_currency", "embodied_hours", "transfer_hours", "transfer_currency")
  wlv_gloria_panel_assert(all(vapply(detail[domestic, flows, drop = FALSE],
    function(x) is.numeric(x) && all(is.finite(x)) && all(x == 0), logical(1L))),
    "Domestic native trade coordinates must be exact zeros before panel exclusion")
  list(data = detail[!domestic, , drop = FALSE], transformation = list(
    policy = "international_pairs_only_after_exact_zero_domestic_check",
    source_rows = nrow(detail), panel_rows = sum(!domestic), domestic_zero_rows_excluded = sum(domestic),
    source_artifact_preserved = TRUE, international_values_unchanged = TRUE))
}

wlv_gloria_panel_read_detail <- function(run, receipt, pin = NULL) {
  artifact <- receipt$trade_detail
  wlv_gloria_panel_assert(is.list(artifact) && identical(artifact$path, "trade-detail.rds") &&
    identical(artifact$format, "rds") && isTRUE(artifact$exact_round_trip) && isTRUE(receipt$exact_rds_round_trip) &&
    is.character(artifact$sha256) && length(artifact$sha256) == 1L && grepl("^[a-f0-9]{64}$", artifact$sha256) &&
    identical(receipt$files[[artifact$path]], artifact$sha256), "Missing or inconsistent authenticated RDS trade detail")
  path <- file.path(run, artifact$path)
  if (is.null(pin)) wlv_gloria_panel_assert(identical(wlv_gloria_panel_sha(path), artifact$sha256), "Trade detail hash mismatch")
  else pin(path, artifact$sha256)
  wlv_gloria_panel_detail(readRDS(path))
}

wlv_gloria_panel_labour_summary <- function(metadata, totals, receipt) {
  a <- wlv_gloria_panel_assert; h <- metadata$hours_assumptions
  a(identical(metadata$schema, "wlv-gloria-labour/1") && identical(metadata$source, "GLORIA") &&
    identical(metadata$version, "060") && identical(metadata$currency, "USD") && identical(metadata$hours_unit, "hour") &&
    identical(as.integer(metadata$year), as.integer(receipt$year)) && identical(metadata$policies, totals$labour_policies) &&
    identical(metadata$inputs[["nodes.csv"]]$sha256, receipt$inputs[["nodes.csv"]]), "Labour metadata differs from the certified annual inputs or policies")
  a(identical(h$schema, "wlv-gloria-hours-assumptions/1") && identical(as.integer(h$year), as.integer(receipt$year)) &&
    identical(h$operational_source_employment, metadata$policies$operational_source_employment) &&
    identical(h$population_assumption, metadata$policies$population_assumption), "Labour population assumptions disagree")
  alpha <- as.numeric(metadata$policies$mixed_income_labour_share)
  a(length(alpha) == 1L && is.finite(alpha) && alpha >= 0 && alpha <= 1, "Invalid mixed-income labour fraction")
  compact <- list(year = as.integer(receipt$year), people_unit = metadata$people_unit,
    employment_population = metadata$employment_population, operational_source_employment = h$operational_source_employment,
    population_assumption = h$population_assumption, hours_scope = h$hours_scope,
    employee_hours_policy = metadata$policies$employee_hours_policy, mixed_income_labour_share = alpha,
    nodes = metadata$summary$nodes, complete = metadata$summary$complete,
    scenario = h$scenario, parameters = h$parameters, hours_per_source_employment_unit = h$hours_per_source_employment_unit,
    hours_levels = h$summary$hours_levels, employee_share_levels = h$summary$share_levels,
    employee_share_hierarchy = h$policies$employee_share_hierarchy, temporal_policy = h$policies$temporal_policy,
    standard_weekly_hours = h$policies$standard_weekly_hours, standard_weeks_per_year = h$policies$standard_weeks_per_year)
  # Synthetic small fixtures may omit the operational hierarchy; never label them as the principal policy.
  if (!is.null(h$parameters)) {
    counts <- unlist(h$summary$share_levels, use.names = TRUE)
    operational_levels <- c("country_observed_section", "country_observed_pooled_sections", "country_observed_macro",
      "country_observed_national", "country_ILO_modelled_national", "global_observed_section",
      "global_observed_pooled_sections", "global_observed_macro", "global_ILO_modelled_national", "global_observed_national",
      "explicit_fallback_parameter")
    a(length(compact$nodes) == 1L && is.finite(compact$nodes) && compact$nodes > 0 &&
      length(counts) > 0L && all(is.finite(counts)) && all(counts >= 0) && all(counts == floor(counts)) &&
      sum(counts) == compact$nodes && identical(as.numeric(h$parameters$mixed_income_labour_share), alpha) &&
      is.character(unlist(h$policies$employee_share_hierarchy)) &&
      all(names(counts) %in% c(operational_levels, unlist(h$policies$employee_share_hierarchy))), "Invalid annual labour hierarchy coverage")
    fallback <- h$parameters$fallback_employee_share
    a(length(fallback) == 1L && is.finite(fallback) && fallback >= 0 && fallback <= 1, "Invalid explicit employee-share fallback")
    compact$fallback_nodes <- if ("explicit_fallback_parameter" %in% names(counts)) unname(counts[["explicit_fallback_parameter"]]) else 0L
  }
  compact
}

wlv_gloria_panel_read_labour <- function(receipt, totals, pin = NULL, campaign = NULL) {
  a <- wlv_gloria_panel_assert
  check <- function(path, expected) {
    a(is.character(path) && length(path) == 1L && grepl("^([A-Za-z]:[/\\\\]|/|\\\\\\\\)", path) &&
      is.character(expected) && length(expected) == 1L && grepl("^[a-f0-9]{64}$", expected), "Missing explicit authenticated labour path")
    path <- normalizePath(path, winslash = "/", mustWork = TRUE)
    if (!is.null(campaign)) a(startsWith(tolower(path), paste0(tolower(normalizePath(campaign, winslash = "/")), "/")), "Labour input must remain in the declared campaign")
    if (is.null(pin)) a(identical(wlv_gloria_panel_sha(path), expected), "Labour input hash mismatch") else pin(path, expected)
    path
  }
  labour_path <- check(receipt$labour_path, receipt$labour_sha256)
  metadata_path <- check(receipt$labour_metadata_path, receipt$labour_metadata_sha256)
  metadata <- jsonlite::read_json(metadata_path)
  a(identical(metadata$files[[basename(labour_path)]]$sha256, receipt$labour_sha256), "Labour sidecar file hash mismatch")
  summary <- wlv_gloria_panel_labour_summary(metadata, totals, receipt)
  list(path = labour_path, sha256 = receipt$labour_sha256, metadata_path = metadata_path,
    metadata_sha256 = receipt$labour_metadata_sha256, summary = summary)
}

wlv_gloria_panel_labour_notes <- function(by_year) {
  a <- wlv_gloria_panel_assert
  signatures <- vapply(by_year, function(x) jsonlite::toJSON(x[c("operational_source_employment", "employee_hours_policy",
    "mixed_income_labour_share", "parameters", "employee_share_hierarchy", "standard_weekly_hours", "standard_weeks_per_year")],
    auto_unbox = TRUE, null = "null", digits = 17), character(1L))
  if (length(unique(signatures)) != 1L) return(list(
    en = "Labour assumptions vary by year; annual working schedules, mixed-income fractions and employee-share hierarchy coverage are explicit in the annual summary and provenance.",
    pt = "Os pressupostos laborais variam por ano; jornadas, frações do rendimento misto e cobertura da hierarquia de participação dos empregados estão explícitas no resumo anual e na proveniência."))
  first <- by_year[[1L]]
  fmt <- function(x, lang) format(x, trim = TRUE, scientific = FALSE, decimal.mark = if (lang == "pt") "," else ".", big.mark = if (lang == "pt") "." else ",")
  alpha_pt <- fmt(first$mixed_income_labour_share, "pt"); alpha_en <- fmt(first$mixed_income_labour_share, "en")
  en <- paste0("Labour-income assumption: D.1 + ", alpha_en, " × net mixed income B.3n; this is an explicit split, with no additional value added.")
  pt <- paste0("Hipótese de renda laboral: D.1 + ", alpha_pt, " × rendimento misto líquido B.3n; é uma divisão explícita, sem acrescentar valor adicionado.")
  if (identical(first$operational_source_employment, "fte_proxy")) {
    hours <- first$parameters$annual_hours; weekly <- first$standard_weekly_hours; weeks <- first$standard_weeks_per_year
    a(length(hours) == 1L && is.finite(hours) && hours > 0 && length(weekly) == 1L && length(weeks) == 1L &&
      is.finite(weekly) && is.finite(weeks) && identical(as.numeric(hours), as.numeric(weekly * weeks)) &&
      all(vapply(by_year, function(x) identical(as.numeric(x$hours_per_source_employment_unit), as.numeric(hours)), logical(1L))), "FTE working schedule must match its explicit weekly basis")
    en <- paste(en, paste0("Each modelled GLORIA employment unit is treated as an FTE proxy with ", fmt(hours, "en"), " h = ", weekly, " × ", weeks,
      " per year, without deductions for leave, holidays or absence; this schedule is assumed, not observed."))
    pt <- paste(pt, paste0("Cada unidade de emprego modelado GLORIA é tratada como proxy FTE com ", fmt(hours, "pt"), " h = ", weekly, " × ", weeks,
      " por ano, sem desconto de férias, feriados ou ausências; a jornada é suposta, não observada."))
  }
  if (identical(first$employee_hours_policy, "proportional")) {
    en <- paste(en, "Employee hours follow H_E = p × H, assuming equal mean annual hours for employees and other workers.")
    pt <- paste(pt, "As horas dos empregados seguem H_E = p × H, assumindo jornada média anual igual para empregados e demais trabalhadores.")
  }
  if (!is.null(first$parameters)) {
    hierarchy <- unlist(first$employee_share_hierarchy)
    a(length(hierarchy) > 0 && identical(tail(hierarchy, 1L), "explicit_fallback_parameter"), "Employee-share hierarchy requires an explicit last fallback")
    fallback <- first$parameters$fallback_employee_share
    en <- paste(en, paste0("Employee shares transfer same-year ILO employee/employment ratios, using country sector, country macrosector, country observed national, country modelled national, global sector and global national pools in the recorded order; the final explicit fallback is p = ", fmt(fallback, "en"), ". There is no silent interpolation or carry-forward."))
    pt <- paste(pt, paste0("As participações dos empregados transferem razões ILO de empregados/ocupados do mesmo ano: setor, macrossetor e total nacional observados, total nacional modelado, pools setoriais e nacionais globais, na ordem registrada; o último fallback explícito é p = ", fmt(fallback, "pt"), ". Não há interpolação ou transporte temporal silencioso."))
    counts_en <- vapply(by_year, function(x) paste0(x$year, ": ", fmt(x$fallback_nodes, "en"), "/", fmt(x$nodes, "en")), character(1L))
    counts_pt <- vapply(by_year, function(x) paste0(x$year, ": ", fmt(x$fallback_nodes, "pt"), "/", fmt(x$nodes, "pt")), character(1L))
    en <- paste(en, "Annual sector/country coordinates using that fallback:", paste(counts_en, collapse = "; "), ". These parameters do not turn modelled GLORIA counts into observed headcounts.")
    pt <- paste(pt, "Coordenadas anuais país/setor que usam esse fallback:", paste(counts_pt, collapse = "; "), ". Esses parâmetros não transformam as contagens modeladas GLORIA em pessoas observadas.")
  }
  list(en = en, pt = pt)
}

wlv_gloria_panel_structural_reconstruction <- function(certificate, lambda) {
  x <- certificate$structural_zero_reconstruction
  if (is.null(x)) return(NULL)
  a <- wlv_gloria_panel_assert; count <- function(value) length(value) == 1L && is.finite(value) && value >= 0 && value == floor(value)
  rows <- x$changed_coordinates
  a(identical(x$identity, "Original A[,j] exactly zero implies original lambda_j=l_j") && identical(x$tolerance_used, FALSE) &&
    count(x$input_columns_exactly_zero) && count(x$changed_components) && x$changed_components <= x$input_columns_exactly_zero &&
    x$input_columns_exactly_zero <= length(lambda) && is.list(rows) && length(rows) == x$changed_components,
    "Invalid structural-zero reconstruction envelope")
  if (length(rows)) {
    labels <- vapply(rows, function(row) row$label, character(1L))
    a(!anyDuplicated(labels) && all(labels %in% names(lambda)) && all(vapply(rows, function(row) {
      scalar <- function(v) is.numeric(v) && length(v) == 1L && is.finite(v)
      scalar(row$before) && scalar(row$after) && scalar(row$direct) && row$after >= 0 &&
        identical(as.numeric(row$after), as.numeric(row$direct)) && row$before != row$after &&
        identical(as.numeric(lambda[[row$label]]), as.numeric(row$after))
    }, logical(1L))), "Structural-zero coordinates differ from the recertified lambda")
  }
  x
}

wlv_gloria_panel_lambda_fingerprint <- function(lambda) {
  labels <- names(lambda)
  wlv_gloria_panel_assert(is.numeric(lambda) && length(lambda) > 0L && all(is.finite(lambda)) && all(lambda >= 0) &&
    is.character(labels) && length(labels) == length(lambda) && !anyNA(labels) && all(nzchar(labels)) &&
    !anyDuplicated(labels) && !any(grepl("[\r\n\t]", labels)), "Invalid original lambda vector identity")
  payload <- paste(enc2utf8(labels), sprintf("%.17g", as.numeric(lambda)), sep = "\t", collapse = "\n")
  unclass(tolower(as.character(openssl::md5(charToRaw(enc2utf8(payload))))))
}

wlv_gloria_panel_numerical_acceptance <- function(receipt, totals, certificate, lambda) {
  a <- wlv_gloria_panel_assert; acceptance <- receipt$numerical_acceptance
  fields <- c("method", "accepted", "original_gate_passed", "scaled_native_certificate_passed",
    "native_original_certificate_passed", "forward_error_budget", "lambda_fingerprint")
  bool <- function(x) is.logical(x) && length(x) == 1L && !is.na(x)
  a(is.list(acceptance) && all(fields %in% names(acceptance)) && identical(acceptance, totals$numerical_acceptance) &&
    isTRUE(acceptance$accepted) && acceptance$method %in% c("native_original", "output_scaled_original_posteriori") &&
    identical(as.numeric(acceptance$forward_error_budget), 1e-8) &&
    all(vapply(acceptance[c("original_gate_passed", "scaled_native_certificate_passed", "native_original_certificate_passed")], bool, logical(1L))),
    "Missing or inconsistent numerical acceptance")
  a(identical(receipt$native_solver_returned, isTRUE(acceptance$native_original_certificate_passed) ||
      isTRUE(acceptance$scaled_native_certificate_passed)), "Native solver return flag must match declared native approvals")
  a(identical(certificate$schema, "wlv-gloria-numerical-certificate/1") && is.list(certificate$acceptance) &&
    identical(certificate$acceptance[fields], acceptance[fields]) &&
    identical(certificate$lambda_fingerprint, acceptance$lambda_fingerprint) &&
    identical(wlv_gloria_panel_lambda_fingerprint(lambda), acceptance$lambda_fingerprint), "Numerical certificate differs from persisted original lambda")
  if (!is.null(certificate$year)) a(identical(as.integer(certificate$year), as.integer(receipt$year)), "Numerical certificate year mismatch")
  structural <- wlv_gloria_panel_structural_reconstruction(certificate, lambda)
  if (acceptance$method == "native_original") {
    a(isTRUE(acceptance$original_gate_passed) && isTRUE(acceptance$native_original_certificate_passed) &&
      identical(acceptance$scaled_native_certificate_passed, FALSE) && is.null(structural), "Native original acceptance requires original approval")
    return(list(acceptance = acceptance, certificate = certificate, original_exact_bound = NA_real_,
      original_componentwise_candidate_budget_passed = NA))
  }
  proof <- certificate$original_forward_certificate
  a(identical(acceptance$original_gate_passed, FALSE) && identical(acceptance$native_original_certificate_passed, FALSE) &&
    identical(receipt$depreciation, "zero") && is.list(proof) && isTRUE(proof$passed) &&
    identical(proof$norm, "infinity relative to exact solution of supplied floating-point original A and l") &&
    identical(as.numeric(proof$forward_error_budget), 1e-8) &&
    length(proof$relative_to_exact_original_solution_bound) == 1L && is.finite(proof$relative_to_exact_original_solution_bound) &&
    proof$relative_to_exact_original_solution_bound >= 0 && proof$relative_to_exact_original_solution_bound <= 1e-8,
    "Scaled candidate requires a guarded original exact-solution certificate")
  if (!is.null(proof$original_rcond_gate_reclassified)) a(identical(proof$original_rcond_gate_reclassified, FALSE), "Original rcond rejection must remain rejected")
  list(acceptance = acceptance, certificate = certificate,
    structural_zero_reconstruction = structural,
    original_exact_bound = proof$relative_to_exact_original_solution_bound,
    original_componentwise_candidate_budget_passed = if (bool(proof$componentwise_within_budget)) proof$componentwise_within_budget else NA)
}

wlv_gloria_panel_read_numerical <- function(run, receipt, totals, nodes, pin = NULL) {
  artifact <- receipt$numerical_acceptance$original_certificate
  wlv_gloria_panel_assert(is.list(artifact) && identical(artifact$path, "numerical-certificate.json") &&
    is.character(artifact$sha256) && length(artifact$sha256) == 1L && grepl("^[a-f0-9]{64}$", artifact$sha256) &&
    identical(receipt$files[[artifact$path]], artifact$sha256) && is.character(receipt$files[["native-solution.rds"]]),
    "Missing authenticated original numerical certificate")
  check <- function(name, expected) {
    path <- file.path(run, name)
    if (is.null(pin)) wlv_gloria_panel_assert(identical(wlv_gloria_panel_sha(path), expected), paste("Numerical artifact hash mismatch:", name))
    else pin(path, expected)
    path
  }
  path <- check(artifact$path, artifact$sha256)
  certificate <- jsonlite::read_json(path)
  solution <- readRDS(check("native-solution.rds", receipt$files[["native-solution.rds"]]))
  wlv_gloria_panel_assert(identical(names(solution$lambda), paste(nodes$country, nodes$sector, sep = " :: ")) &&
    identical(as.numeric(solution$lambda), as.numeric(nodes$lambda_hours_per_usd)), "Original solution and node lambda differ")
  value <- wlv_gloria_panel_numerical_acceptance(receipt, totals, certificate, solution$lambda)
  value$path <- normalizePath(path, winslash = "/", mustWork = TRUE); value$sha256 <- artifact$sha256
  value
}

wlv_gloria_panel_numerical_notes <- function(by_year) {
  scaled <- vapply(by_year, function(x) identical(x$method, "output_scaled_original_posteriori"), logical(1L))
  if (!any(scaled)) return(list(en = "Numerical acceptance: the original system passed the unchanged native solver criteria in every declared year.",
    pt = "Aceitação numérica: o sistema original passou pelos critérios inalterados do solver nativo em todos os anos declarados."))
  native_scaled <- sum(vapply(by_year[scaled], function(x) isTRUE(x$scaled_native_certificate_passed), logical(1L)))
  list(en = paste0("Numerical acceptance: in ", sum(scaled), " year(s) the original native gate remains rejected. An output-scaled candidate is accepted only by an independent guarded certificate on the stored original A and l, with infinity-norm error relative to their exact solution at most 1e-8. ", native_scaled,
      " of those years also passed the scaled native criteria; the other candidates do not claim native approval. This bound is not a componentwise guarantee or a bound on source uncertainty. Annual gates, fingerprints and proofs remain in provenance."),
    pt = paste0("Aceitação numérica: em ", sum(scaled), " ano(s), o gate nativo original permanece reprovado. Um candidato em escala de produção só é aceito mediante certificado independente protegido sobre A e l originais armazenados, com erro na norma infinita relativo à sua solução exata de no máximo 1e-8. ", native_scaled,
      " desses anos também passaram pelos critérios nativos da representação escalada; os demais candidatos não alegam aprovação nativa. Esse limite não garante erro por componente nem limita a incerteza da fonte. Gates anuais, fingerprints e provas ficam na proveniência."))
}

wlv_gloria_panel_source_notes <- function(accounting_by_year) {
  temporal_en <- "GLORIA 060 temporal scope: 1990–2023 are modelled historical estimates; 2024–2029 are source projections. Employment, working time and the resulting labour values follow the execution's explicit assumptions."
  temporal_pt <- "Recorte temporal GLORIA 060: 1990–2023 são estimativas históricas modeladas; 2024–2029 são projeções da fonte. Emprego, jornada e os valores-trabalho resultantes seguem as hipóteses explícitas da execução."
  precision <- lapply(accounting_by_year, function(accounting) {
    policy <- accounting$policy$source_rounding
    if (is.null(policy)) return(NULL)
    wlv_gloria_panel_assert(identical(policy$kind, "significant_digits") && isTRUE(policy$assumption) &&
      length(policy$digits) == 1L && is.finite(policy$digits) && policy$digits %in% 1:15 &&
      identical(policy$zero_policy, "exact_published_zero"), "Invalid declared source precision")
    validation <- accounting$source_rounding_validation
    wlv_gloria_panel_assert(all(c("T", "Y", "V") %in% names(validation)) && all(vapply(validation[c("T", "Y", "V")],
      function(x) isTRUE(x$all_published_values_on_declared_grid) && isTRUE(x$digits == policy$digits) &&
        length(x$cells_checked) == 1L && is.finite(x$cells_checked) && x$cells_checked > 0 &&
        identical(as.integer(x$grid_violation_count), 0L), logical(1L))),
      "Published precision requires complete original-text validation")
    policy
  })
  available <- Filter(Negate(is.null), precision)
  if (!length(available)) return(list(en = temporal_en, pt = temporal_pt, precision_by_year = precision))
  digits <- unique(vapply(available, function(x) as.integer(x$digits), integer(1L)))
  if (length(available) == length(precision) && length(digits) == 1L) {
    precision_en <- paste0("Published monetary precision: the execution explicitly assumes rounding to ", digits,
      " significant digits, inferred from the original CSV text and checked in every T/Y/V cell. This is an execution assumption, not a precision declaration in the release notes. Published values and exact published zeros are preserved; no rebalancing is applied.")
    precision_pt <- paste0("Precisão monetária publicada: a execução assume explicitamente arredondamento a ", digits,
      " algarismos significativos, inferido da escrita dos CSVs originais e conferido em todas as células T/Y/V. É hipótese da execução, não declaração de precisão nas notas da versão. Valores e zeros publicados exatos são preservados; não há rebalanceamento.")
  } else {
    precision_en <- "Published monetary precision follows the explicit, original-text-validated annual assumptions in provenance. Published values and exact published zeros are preserved; no rebalancing is applied."
    precision_pt <- "A precisão monetária publicada segue as hipóteses anuais explícitas, conferidas no texto original e registradas na proveniência. Valores e zeros publicados exatos são preservados; não há rebalanceamento."
  }
  list(en = paste(temporal_en, precision_en), pt = paste(temporal_pt, precision_pt), precision_by_year = precision)
}

wlv_gloria_panel_depreciation_notes <- function(scenario) {
  wlv_gloria_panel_assert(length(scenario) == 1L && scenario %in% c("zero", "gfcf_positive_cfc"), "Unsupported GLORIA depreciation scenario")
  if (scenario == "zero") return(list(
    en = "Depreciation scenario D=0: labour values, HFCE reproduction and surplus rates exclude embodied depreciation. Published CFC is preserved with its original sign as a source flow, including negative coordinates; no CFC supplier allocation is included. A CFC extension remains pending. No capital stock or profit rate is available.",
    pt = "Cenário de depreciação D=0: valores-trabalho, reprodução HFCE e taxas de mais-valor excluem a depreciação incorporada. O CFC publicado é preservado com seu sinal original como fluxo da fonte, inclusive nas coordenadas negativas; não há alocação do CFC entre fornecedores neste cenário. A extensão com CFC permanece pendente. Estoque de capital e taxa de lucro estão indisponíveis."))
  list(en = "Depreciation scenario gfcf_positive_cfc: native nonnegative CFC is allocated with the positive national GFCF supplier profile before the productive boundary. Labour values and derived surplus rates include this modelled depreciation. CFC is a flow; no capital stock or profit rate is available.",
    pt = "Cenário de depreciação gfcf_positive_cfc: CFC nativo não negativo alocado pelo perfil fornecedor positivo da FBCF nacional antes do recorte produtivo. Os valores-trabalho e as taxas derivadas incluem essa depreciação modelada. CFC é fluxo; estoque de capital e taxa de lucro estão indisponíveis.")
}

wlv_gloria_panel_coverage_notes <- function() {
  list(
    en = "Rate coverage: complete labour inputs do not imply complete economic coverage. Employee and all-worker surplus rates require compatible population, hours and income, nonnegative labour income, positive reproduction and complete coverage of the declared productive scope. Unavailable national or world rates remain missing; no partial aggregate is substituted. This does not imply missing labour values or trade flows, whose acceptance is checked separately. Annual summaries report available rate nodes and the unchanged native world rates; detailed reasons remain in income coverage provenance.",
    pt = "Cobertura das taxas: insumos laborais completos não implicam cobertura econômica integral. As taxas de empregados e de todos os trabalhadores exigem população, horas e renda compatíveis, renda do trabalho não negativa, reprodução positiva e cobertura integral do recorte produtivo declarado. Taxas nacionais ou mundiais indisponíveis permanecem ausentes; não se substituem por agregados parciais. Isso não implica ausência de valores-trabalho ou de comércio, cuja aceitação é verificada separadamente. O resumo anual informa nós com taxas disponíveis e as taxas mundiais nativas preservadas; os motivos detalhados permanecem na proveniência de cobertura de renda.")
}

wlv_gloria_panel_rate_coverage <- function(nodes, labour_summary, totals) {
  fields <- c("people_total", "hours_total", "employees", "hours_employees", "compensation_empe", "labour_income_total")
  wlv_gloria_panel_assert(all(c(fields, "productive", "employee_surplus_rate", "all_worker_surplus_rate") %in% names(nodes)) &&
    !anyNA(nodes$productive) && identical(as.integer(labour_summary$nodes), nrow(nodes)) &&
    all(fields %in% names(labour_summary$complete)) && all(vapply(fields, function(field)
      identical(isTRUE(labour_summary$complete[[field]]), all(is.finite(nodes[[field]]))), logical(1L))),
    "Invalid annual rate coverage inputs")
  complete <- Reduce(`&`, lapply(nodes[fields], is.finite))
  productive <- as.logical(nodes$productive)
  data.frame(labour_input_complete_nodes = sum(complete),
    productive_scope_nodes = sum(productive),
    employee_rate_available_nodes = sum(productive & is.finite(nodes$employee_surplus_rate)),
    all_worker_rate_available_nodes = sum(productive & is.finite(nodes$all_worker_surplus_rate)),
    world_employee_surplus_rate_ratio = if (is.null(totals$employee_surplus_rate)) NA_real_ else totals$employee_surplus_rate,
    world_all_worker_surplus_rate_ratio = if (is.null(totals$all_worker_surplus_rate)) NA_real_ else totals$all_worker_surplus_rate)
}

wlv_gloria_panel_dictionary <- function(depreciation = "zero") {
  depreciation_notes <- wlv_gloria_panel_depreciation_notes(depreciation)
  spec <- list(
    c("emp.s.un", "Modelled GLORIA employment", "Emprego modelado GLORIA", "Labour and employment", "integer", "gloria_modelled_employment_unit"),
    c("empe.s.un", "Employee proxy under the explicit population policy", "Proxy de assalariados sob a política explícita de população", "Labour and employment", "integer", "gloria_modelled_employment_unit"),
    c("gloria_productive_employees.s.un", "Productive employee proxy", "Proxy de assalariados produtivos", "Labour and employment", "integer", "gloria_modelled_employment_unit"),
    c("gloria_hours_per_employee_p.m.mv", "Estimated annual hours per productive employee proxy", "Horas anuais estimadas por proxy de assalariado produtivo", "Labour and employment", "value", "abstract_labour_hour_per_gloria_modelled_employment_unit"),
    c("gloria_reproduction_per_employee_p.m.mv", "Reproduction value per productive employee proxy", "Valor de reprodução por proxy de assalariado produtivo", "Wages and value of labour force", "value", "abstract_labour_hour_per_gloria_modelled_employment_unit"),
    c("hours_worked.emp.s.hr", "Estimated annual hours worked", "Horas anuais trabalhadas estimadas", "Labour and employment", "hours", "hour"),
    c("hours_worked.empe.s.hr", "Estimated annual employee hours", "Horas anuais dos assalariados estimadas", "Labour and employment", "hours", "hour"),
    c("abstract_labour.emp.s.mv", "Abstract labour performed", "Trabalho abstrato realizado", "Labour and employment", "value", "abstract_labour_hour"),
    c("gdp.s.mv", "New value in productive sectors", "Valor novo nos setores produtivos", "Product", "value", "abstract_labour_hour"),
    c("gdp.s.us", "Gross value added at basic prices (USD)", "Valor adicionado bruto a preços básicos (USD)", "Product", "usd", "usd"),
    c("gdp.p.s.us", "Productive gross value added (USD)", "Valor adicionado bruto produtivo (USD)", "Product", "usd", "usd"),
    c("gloria_net_value_added.s.us", "Net value added (USD)", "Valor adicionado líquido (USD)", "Product", "usd", "usd"),
    c("gross_output.s.us", "Gross output (USD)", "Produção bruta (USD)", "Product", "usd", "usd"),
    c("gross_output.s.mv", "Gross output in labour value", "Produção bruta em valor-trabalho", "Product", "value", "abstract_labour_hour"),
    c("gloria_lambda.s.hr_usd", "Labour value per USD of output", "Valor-trabalho por USD de produção", "Product", "value", "abstract_labour_hour_per_usd"),
    c("compensation.empe.s.us", "Employee compensation (USD)", "Remuneração dos empregados (USD)", "Wages and value of labour force", "usd", "usd"),
    c("compensation.emp.s.us", "Labour income under the explicit mixed-income policy", "Renda laboral sob a política explícita de renda mista", "Wages and value of labour force", "usd", "usd"),
    c("gloria_mixed_income_net.s.us", "Net mixed income (USD)", "Renda mista líquida (USD)", "Wages and value of labour force", "usd", "usd"),
    c("gloria_operating_surplus_net.s.us", "Net operating surplus (USD)", "Excedente operacional líquido (USD)", "Surplus value", "usd", "usd"),
    c("labour_force_value.s.mv", "Employee reproduction value", "Valor de reprodução dos assalariados", "Wages and value of labour force", "value", "abstract_labour_hour"),
    c("labour_force_value.emp.s.mv", "All-worker reproduction value", "Valor de reprodução dos ocupados sob a política", "Wages and value of labour force", "value", "abstract_labour_hour"),
    c("surplus_value.empe_p.r.pc", "Employee surplus rate in productive scope", "Taxa de mais-valor assalariada no recorte produtivo", "Surplus value", "percent", "ratio"),
    c("surplus_value.emp_p.r.pc", "All-worker surplus rate in productive scope", "Taxa de mais-valor dos ocupados no recorte produtivo", "Surplus value", "percent", "ratio"),
    c("capital_depreciation.s.us", "Consumption of fixed capital (USD)", "Consumo de capital fixo (USD)", "Capital", "usd", "usd"),
    c("gloria_depreciation.s.mv", "Embodied labour in CFC", "Trabalho incorporado no CFC", "Capital", "value", "abstract_labour_hour"),
    c("exports.s.us", "Exports (USD)", "Exportações (USD)", "Trade", "usd", "usd"),
    c("imports.s.us", "Imports (USD)", "Importações (USD)", "Trade", "usd", "usd"),
    c("trade_balance.s.us", "Trade balance (USD)", "Saldo comercial (USD)", "Trade", "usd", "usd"),
    c("exports.s.mv", "Labour embodied in exports", "Trabalho incorporado nas exportações", "Trade", "value", "abstract_labour_hour"),
    c("imports.s.mv", "Labour embodied in imports", "Trabalho incorporado nas importações", "Trade", "value", "abstract_labour_hour"),
    c("trade_balance.s.mv", "Labour trade balance", "Saldo comercial em trabalho", "Trade", "value", "abstract_labour_hour"),
    c("trade_transfers.p.s.mv", "Net productive trade transfers", "Transferências comerciais produtivas líquidas", "Trade", "value", "abstract_labour_hour"),
    c("trade_transfers.p.m.pc", "Net productive transfers / new value", "Transferências produtivas líquidas / valor novo", "Trade", "percent", "ratio"))
  d <- as.data.frame(do.call(rbind, spec), stringsAsFactors = FALSE)
  names(d) <- c("code", "label_en", "label_pt", "group", "type", "canonical_unit")
  if (depreciation == "zero") {
    d$label_en[d$code == "gloria_depreciation.s.mv"] <- "Modelled embodied depreciation (D=0)"
    d$label_pt[d$code == "gloria_depreciation.s.mv"] <- "Depreciação incorporada do cenário (D=0)"
  }
  d$description_en <- paste(d$label_en, "Native GLORIA 060; strict productive boundary; current USD; authenticated estimated labour policy. Missing operands remain unavailable.")
  d$description_pt <- paste(d$label_pt, "GLORIA 060 nativo; recorte produtivo estrito; USD correntes; política estimada de trabalho autenticada. Operandos ausentes permanecem indisponíveis.")
  idx <- d$code == "emp.s.un"
  d$description_en[idx] <- "Source-modelled employment: ReadMe declares ppl; release notes describe FTE and estimation from compensation / annual wage. This is not an observed headcount; the execution's explicit population interpretation is authoritative."
  d$description_pt[idx] <- "Emprego modelado pela fonte: o ReadMe declara ppl; as notas descrevem FTE e estimação por remuneração / salário anual. Não é contagem observada de pessoas; vale a interpretação explícita de população da execução."
  idx <- d$code == "gloria_lambda.s.hr_usd"
  d$description_pt[idx] <- "λ setorial em horas abstratas por USD; no país, média ponderada pela produção bruta. Não se somam coeficientes setoriais."
  d$description_en[idx] <- "Sector lambda in abstract hours per USD; national output-weighted average. Sector coefficients are not summed."
  idx <- d$code == "compensation.emp.s.us"
  d$description_pt[idx] <- "C_E + α B.3n, com fração laboral α explícita na proveniência. Não acrescenta valor adicionado e não extrapola C_E/p."
  d$description_en[idx] <- "C_E + alpha B.3n, with explicit labour fraction alpha in provenance; no additional value added or C_E/p extrapolation."
  idx <- d$code %in% c("gloria_productive_employees.s.un", "gloria_hours_per_employee_p.m.mv", "gloria_reproduction_per_employee_p.m.mv")
  d$description_pt[idx] <- paste(d$label_pt[idx], "Recorte produtivo estrito da execução. No país, razões de somas sobre a mesma população: ΣH_E/ΣE e Σ(C_Eλ_HFCE)/ΣE. Emprego e horas modelados sob hipóteses explícitas; não representam contagem observada nem uma jornada observada. Cobertura ausente ou reprodução negativa mantém a respectiva média indisponível.")
  d$description_en[idx] <- paste(d$label_en[idx], "Execution's strict productive scope. National ratios of sums over the same population: sum(H_E)/sum(E) and sum(C_E*lambda_HFCE)/sum(E). Employment and hours are modelled under explicit assumptions, not observed headcount or observed working time. Missing coverage or negative reproduction keeps its mean unavailable.")
  d$description_en <- paste(d$description_en, depreciation_notes$en)
  d$description_pt <- paste(d$description_pt, depreciation_notes$pt)
  d$reverted <- FALSE; d$display_unit <- ifelse(d$canonical_unit == "ratio", "percent", d$canonical_unit)
  d$display_multiplier <- ifelse(d$canonical_unit == "ratio", 100, 1)
  d$index_base_year <- NA_integer_; d$index_storage_base <- NA_real_
  d
}

# Pure annual conversion also serves focused fixture tests without official data.
wlv_gloria_panel_values <- function(nodes, detail, countries, dictionary = wlv_gloria_panel_dictionary()) {
  detail <- wlv_gloria_panel_detail(detail)
  cc <- unique(as.character(nodes$country)); ss <- unique(as.character(nodes$sector))
  key <- function(c, s) paste(c, s, sep = "\034")
  keys <- key(nodes$country, nodes$sector)
  order <- match(key(rep(cc, each = length(ss)), rep(ss, times = length(cc))), keys)
  wlv_gloria_panel_assert(!anyDuplicated(keys) && !anyNA(order) && nrow(nodes) == length(order), "Incomplete native sector grid")
  nodes <- nodes[order, , drop = FALSE]; p <- as.logical(nodes$productive)
  direct <- list("emp.s.un" = nodes$people_total, "empe.s.un" = nodes$employees,
    "gloria_productive_employees.s.un" = ifelse(p, nodes$employees, 0),
    "gloria_hours_per_employee_p.m.mv" = ifelse(p, wlv_gloria_panel_ratio(nodes$hours_employees, nodes$employees), NA_real_),
    "gloria_reproduction_per_employee_p.m.mv" = ifelse(p & is.finite(nodes$employee_reproduction_hours) & nodes$employee_reproduction_hours >= 0,
      wlv_gloria_panel_ratio(nodes$employee_reproduction_hours, nodes$employees), NA_real_),
    "hours_worked.emp.s.hr" = nodes$hours_total, "hours_worked.empe.s.hr" = nodes$hours_employees,
    "abstract_labour.emp.s.mv" = nodes$hours_total, "gdp.s.mv" = nodes$new_value_hours,
    "gdp.s.us" = nodes$value_added, "gdp.p.s.us" = ifelse(p, nodes$value_added, 0),
    "gloria_net_value_added.s.us" = nodes$net_value_added_usd,
    "gross_output.s.us" = nodes$x, "gross_output.s.mv" = nodes$gross_output_hours,
    "gloria_lambda.s.hr_usd" = nodes$lambda_hours_per_usd,
    "compensation.empe.s.us" = nodes$compensation_empe, "compensation.emp.s.us" = nodes$labour_income_total,
    "gloria_mixed_income_net.s.us" = nodes$mixed_income_net,
    "gloria_operating_surplus_net.s.us" = nodes$operating_surplus_net,
    "labour_force_value.s.mv" = nodes$employee_reproduction_hours,
    "labour_force_value.emp.s.mv" = nodes$all_worker_reproduction_hours,
    "surplus_value.empe_p.r.pc" = nodes$employee_surplus_rate,
    "surplus_value.emp_p.r.pc" = nodes$all_worker_surplus_rate,
    "capital_depreciation.s.us" = nodes$cfc, "gloria_depreciation.s.mv" = nodes$depreciation_embodied_hours)
  aggregate_detail <- function(column, origin = TRUE, productive = FALSE) {
    values <- detail[[column]] * if (productive) detail$productive else 1
    code <- if (origin) detail$country else detail$partner
    group <- factor(key(code, detail$sector), levels = keys[order])
    sums <- tapply(values, group, sum)
    # Every native country/sector needs its partners; unexplained gaps are not zero.
    as.numeric(sums)
  }
  for (unit in c("us", "mv")) {
    column <- if (unit == "us") "exports_currency" else "embodied_hours"
    outgoing <- aggregate_detail(column); incoming <- aggregate_detail(column, FALSE)
    direct[[paste0("exports.s.", unit)]] <- outgoing
    direct[[paste0("imports.s.", unit)]] <- incoming
    direct[[paste0("trade_balance.s.", unit)]] <- outgoing - incoming
  }
  net <- aggregate_detail("transfer_hours", productive = TRUE) - aggregate_detail("transfer_hours", FALSE, TRUE)
  direct[["trade_transfers.p.s.mv"]] <- net
  direct[["trade_transfers.p.m.pc"]] <- wlv_gloria_panel_ratio(net, nodes$new_value_hours)
  wlv_gloria_panel_assert(setequal(names(direct), dictionary$code) && all(lengths(direct) == nrow(nodes)), "Indicator fields missing from native run")
  sector <- array(NA_real_, c(nrow(dictionary), length(ss), length(cc)), list(indicator = dictionary$code, sector = ss, country = cc))
  national <- matrix(NA_real_, nrow(dictionary), length(cc), dimnames = list(indicator = dictionary$code, country = cc))
  for (id in dictionary$code) {
    sector[id, , ] <- matrix(direct[[id]], length(ss), length(cc))
    if (dictionary$type[match(id, dictionary$code)] != "percent" && !id %in% c("gloria_lambda.s.hr_usd", "gloria_hours_per_employee_p.m.mv", "gloria_reproduction_per_employee_p.m.mv"))
      national[id, ] <- apply(matrix(direct[[id]], length(ss), length(cc)), 2L, wlv_gloria_panel_sum)
  }
  for (country in cc) {
    selected <- p & nodes$country == country
    employees <- wlv_gloria_panel_sum(nodes$employees[selected])
    count <- nodes$employees[selected]; hours <- nodes$hours_employees[selected]
    hours_covered <- is.finite(count) & count >= 0 & is.finite(hours) & hours >= 0 &
      ((count > 0 & hours > 0) | (count == 0 & hours == 0))
    national["gloria_hours_per_employee_p.m.mv", country] <- if (all(hours_covered))
      wlv_gloria_panel_ratio(wlv_gloria_panel_sum(hours), employees) else NA_real_
    reproduction <- nodes$employee_reproduction_hours[selected]
    income <- nodes$compensation_empe[selected]
    income_covered <- hours_covered & is.finite(income) & income >= 0 &
      is.finite(reproduction) & reproduction >= 0 & (count > 0 | income == 0)
    national["gloria_reproduction_per_employee_p.m.mv", country] <- if (all(income_covered))
      wlv_gloria_panel_ratio(wlv_gloria_panel_sum(reproduction), employees) else NA_real_
  }
  national["gloria_lambda.s.hr_usd", ] <- wlv_gloria_panel_ratio(national["gross_output.s.mv", ], national["gross_output.s.us", ])
  national["trade_transfers.p.m.pc", ] <- wlv_gloria_panel_ratio(national["trade_transfers.p.s.mv", ], national["gdp.s.mv", ])
  countries <- countries[match(cc, countries$country), , drop = FALSE]
  national["surplus_value.empe_p.r.pc", ] <- countries$employee_surplus_rate
  national["surplus_value.emp_p.r.pc", ] <- countries$all_worker_surplus_rate
  list(sector = sector, national = national, countries = cc, sectors = ss)
}

wlv_gloria_panel_export <- function(plan_path, output, campaign, root) {
  a <- wlv_gloria_panel_assert
  campaign <- normalizePath(campaign, winslash = "/", mustWork = TRUE)
  a(tolower(dirname(campaign)) == tolower(file.path(root, "temp")) && basename(campaign) != "054" &&
    jsonlite::read_json(file.path(campaign, ".campaign.json"))$status == "active", "Use an active wlvdb campaign")
  output <- normalizePath(output, winslash = "/", mustWork = FALSE)
  a(startsWith(tolower(output), paste0(tolower(campaign), "/results/")) && !dir.exists(output), "Use a new campaign results directory")
  a(startsWith(tolower(normalizePath(tempdir(), winslash = "/")), paste0(tolower(campaign), "/scratch/")), "Use campaign scratch for TEMP/TMP/TMPDIR")
  pins <- list(); pin <- function(path, expected = NULL) {
    path <- normalizePath(path, winslash = "/", mustWork = TRUE); hash <- wlv_gloria_panel_sha(path)
    a(is.null(expected) || identical(hash, expected), paste("Hash mismatch:", path)); pins[[path]] <<- hash; path
  }
  plan <- jsonlite::read_json(pin(plan_path)); a(identical(plan$schema, "wlv-gloria-panel-export-plan/1"), "Invalid GLORIA export plan")
  pin(file.path(root, "scripts/export_gloria_panel.R"))
  pin(file.path(root, "scripts/run_gloria_year.R"))
  records <- plan$annual; a(length(records) > 0, "No declared completed annual runs")
  years <- vapply(records, function(x) as.character(x$year), character(1L))
  a(all(grepl("^[0-9]{4}$", years)) && !anyDuplicated(years) && identical(years, as.character(sort(as.integer(years)))), "Years must be unique and ordered")
  a(all(as.integer(years) %in% 1990:2029), "Years exceed the GLORIA 060 temporal scope")
  readme <- pin(plan$readme_path, plan$readme_sha256)
  regions <- openxlsx::read.xlsx(readme, sheet = "Regions")
  sector_labels <- openxlsx::read.xlsx(readme, sheet = "Sectors")
  a(nrow(regions) == 164 && nrow(sector_labels) == 120, "Expected official GLORIA 060 native labels")
  labels <- data.frame(code = regions$Region_acronyms, label_en = regions$Region_names,
    label_pt = regions$Region_names, is_aggregate = regions$Region_acronyms %in% c("XAM", "XEU", "XAF", "XAS"),
    is_historical = regions$Region_acronyms == "DYE", stringsAsFactors = FALSE)
  pt <- c(XAM = "Restante das Américas", XEU = "Restante da Europa", XAF = "Restante da África",
    XAS = "Restante da Ásia-Pacífico", DYE = "Iêmen Democrático (Áden; região histórica)")
  labels$label_pt[labels$code %in% names(pt)] <- unname(pt[labels$code[labels$code %in% names(pt)]])
  sectors <- data.frame(code = as.character(sector_labels$Lfd_Nr), label_en = sector_labels$Sector_names,
    label_pt = sector_labels$Sector_names, stringsAsFactors = FALSE)
  dictionary <- wlv_gloria_panel_dictionary(); ids <- dictionary$code; method <- "GLORIA060"
  carray <- array(NA_real_, c(length(years), length(ids), 164), list(year = years, indicator = ids, country = labels$code))
  sarray <- array(NA_real_, c(length(years), length(ids), 120, 164), list(year = years, indicator = ids, sector = sectors$code, country = labels$code))
  variables <- c("exports_mp", "exports_productive_mp", "exports_values", "transfers_values", "transfers_productive_values", "transfers_dp", "transfers_productive_dp")
  bilateral <- array(NA_real_, c(length(years), length(variables), 164, 164), list(year = years, variable = variables, country = labels$code, partner = labels$code))
  quality <- node_quality <- annual <- provenance <- numerical_by_year <- list(); depreciation_scenario <- NULL
  dir.create(file.path(output, "trade", method), recursive = TRUE)
  for (i in seq_along(records)) {
    record <- records[[i]]; year <- years[i]; run <- normalizePath(record$run_path, winslash = "/", mustWork = TRUE)
    receipt_path <- pin(file.path(run, "annual-native-receipt.json")); receipt <- jsonlite::read_json(receipt_path)
    expected_files <- c("nodes.csv", "countries.csv", "bilateral.csv", "income_coverage.csv", "trade-detail.rds", "totals.json",
      "native-solution.rds", "numerical-certificate.json")
    a(identical(receipt$schema, "wlv-gloria-annual-completion/1") && identical(receipt$source, "GLORIA") && identical(receipt$version, "060") &&
      receipt$year == as.integer(year) && identical(receipt$currency, "USD") && identical(receipt$labour_unit, "hour") &&
      identical(receipt$mask, "productive_strict") && receipt$depreciation %in% c("zero", "gfcf_positive_cfc") &&
      all(expected_files %in% names(receipt$files)), "Unsupported or incomplete native annual receipt")
    if (is.null(depreciation_scenario)) depreciation_scenario <- receipt$depreciation
    a(identical(receipt$depreciation, depreciation_scenario), "A GLORIA method cannot combine annual depreciation scenarios")
    for (name in names(receipt$files)) pin(file.path(run, name), receipt$files[[name]])
    a(is.character(record$source_metadata_path) && length(record$source_metadata_path) == 1L &&
      is.character(receipt$inputs[["metadata.json"]]), "Plan must identify source metadata authenticated by the annual receipt")
    source_path <- pin(record$source_metadata_path, receipt$inputs[["metadata.json"]])
    source <- jsonlite::read_json(source_path)
    a(identical(source$schema, "wlv-gloria-prepared/1") && identical(source$source, "GLORIA") && identical(source$version, "060") &&
      source$year == as.integer(year) && identical(source$currency, "USD") && isTRUE(source$accounting$passed) &&
      identical(source$accounting$cost_identity_verified, FALSE), "Invalid prepared-source sales/supply acceptance or unsupported cost certification")
    n <- wlv_gloria_panel_csv(file.path(run, "nodes.csv"), root = root); country <- wlv_gloria_panel_csv(file.path(run, "countries.csv"), root = root)
    detail_view <- wlv_gloria_panel_international_detail(wlv_gloria_panel_read_detail(run, receipt, pin))
    detail <- detail_view$data; totals <- jsonlite::read_json(file.path(run, "totals.json"))
    a(identical(totals$schema, "wlv-gloria-annual/1") && identical(totals$source, "GLORIA") && identical(totals$version, "060") &&
      totals$year == as.integer(year) && identical(totals$currency, "USD") && identical(totals$mask, receipt$mask) &&
      identical(totals$depreciation, receipt$depreciation) && is.finite(totals$beta_hours_per_usd) && totals$beta_hours_per_usd > 0 &&
      isTRUE(totals$source_flows_preserved) && isTRUE(totals$numerical_policy_unchanged) &&
      !isTRUE(totals$capital_stock_available) && !is.null(totals$labour_policies), "Missing native annual acceptance or labour policies")
    a(identical(receipt$csv_numeric_representation, totals$csv_numeric_representation) &&
      isTRUE(receipt$csv_numeric_representation$source_csv_numeric_lexemes_preserved) &&
      identical(receipt$csv_numeric_representation$parser, "jsonlite validated original decimal tokens to binary64"),
      "Annual inputs require the exact original-token numeric CSV reader")
    labour <- wlv_gloria_panel_read_labour(receipt, totals, pin, campaign)
    numerical <- wlv_gloria_panel_read_numerical(run, receipt, totals, n, pin)
    numerical_by_year[[year]] <- numerical$acceptance
    if (depreciation_scenario == "zero") a(all(is.finite(n$depreciation_embodied_hours)) && all(n$depreciation_embodied_hours == 0) &&
      "cfc_allocated_usd" %in% names(n) && all(is.finite(n$cfc_allocated_usd)) && all(n$cfc_allocated_usd == 0), "D=0 must not include allocated or embodied CFC")
    v <- wlv_gloria_panel_values(n, detail, country, dictionary)
    a(identical(v$countries, labels$code) && identical(v$sectors, sectors$code), "Annual axes differ from official ReadMe")
    carray[year, , ] <- v$national; sarray[year, , , ] <- v$sector
    b <- wlv_gloria_panel_csv(file.path(run, "bilateral.csv"), root = root)
    pair <- match(as.vector(outer(labels$code, labels$code, paste)), paste(b$country, b$partner))
    a(nrow(b) == 164^2 && !anyDuplicated(pair) && !anyNA(pair), "Incomplete bilateral coordinates")
    for (variable in variables) bilateral[year, variable, , ] <- matrix(b[[variable]][pair], 164, 164)
    saveRDS(list(schema_version = 2L, method = method, year = as.integer(year), currency = "USD",
      factor_currency_per_hour = 1 / totals$beta_hours_per_usd, data = detail), file.path(output, "trade", method, paste0(year, ".rds")))
    temporal_status <- if (as.integer(year) >= 2024L) "source_forecast" else "source_historical_estimate"
    q <- wlv_gloria_panel_csv(file.path(run, "income_coverage.csv"), root = root); q$year <- as.integer(year); q$method <- method
    q$temporal_status <- temporal_status; quality[[i]] <- q
    node_quality[[i]] <- data.frame(year = as.integer(year), method = method, country = n$country,
      sector = n$sector, productive = n$productive, labour_status = n$labour_status, temporal_status = temporal_status, stringsAsFactors = FALSE)
    annual[[i]] <- data.frame(year = as.integer(year), method = method, beta_hours_per_usd = totals$beta_hours_per_usd,
      equation_max_residual = totals$equation_max_residual, cfc_source_total_usd = totals$cfc_source_total_usd,
      cfc_source_negative_count = sum(n$cfc < 0), cfc_source_negative_total_usd = sum(n$cfc[n$cfc < 0]),
      temporal_status = temporal_status,
      depreciation_scenario = depreciation_scenario,
      numerical_method = numerical$acceptance$method, original_gate_passed = numerical$acceptance$original_gate_passed,
      native_original_certificate_passed = numerical$acceptance$native_original_certificate_passed,
      scaled_native_certificate_passed = numerical$acceptance$scaled_native_certificate_passed,
      original_exact_relative_bound = numerical$original_exact_bound,
      numerical_forward_error_budget = numerical$acceptance$forward_error_budget,
      original_componentwise_candidate_budget_passed = numerical$original_componentwise_candidate_budget_passed,
      structural_zero_changed_components = if (is.null(numerical$structural_zero_reconstruction)) 0L else numerical$structural_zero_reconstruction$changed_components,
      annual_hours_per_source_employment_unit = if (is.null(labour$summary$hours_per_source_employment_unit)) NA_real_ else labour$summary$hours_per_source_employment_unit,
      mixed_income_labour_share = labour$summary$mixed_income_labour_share,
      employee_share_fallback = if (is.null(labour$summary$parameters$fallback_employee_share)) NA_real_ else labour$summary$parameters$fallback_employee_share,
      employee_share_fallback_nodes = if (is.null(labour$summary$fallback_nodes)) NA_real_ else labour$summary$fallback_nodes,
      cost_identity_verified = isTRUE(source$accounting$cost_identity_verified),
      max_basic_input_cost_gap_usd = source$accounting$max_cost_residual_usd)
    annual[[i]] <- cbind(annual[[i]], wlv_gloria_panel_rate_coverage(n, labour$summary, totals))
    provenance[[year]] <- list(receipt_path = receipt_path, receipt_sha256 = wlv_gloria_panel_sha(receipt_path), receipt = receipt,
      source_metadata_path = source_path, source_metadata_sha256 = wlv_gloria_panel_sha(source_path),
      source_accounting = source$accounting, employment_population = source$employment_population,
      source_cfc = totals$source_cfc, cfc_used = totals$cfc_used,
      csv_numeric_representation = totals$csv_numeric_representation,
      trade_panel_transformation = detail_view$transformation,
      labour_input = labour[setdiff(names(labour), "summary")], labour_assumptions = labour$summary,
      numerical_acceptance = numerical$acceptance, numerical_certificate_path = numerical$path,
      numerical_certificate_sha256 = numerical$sha256, numerical_certificate = numerical$certificate,
      temporal_status = temporal_status, depreciation_scenario = depreciation_scenario, labour_policies = totals$labour_policies)
  }
  attr(bilateral, "currency") <- "USD"; attr(bilateral, "labour_unit") <- "hour"
  attr(bilateral, "value_unit") <- "abstract_labour_hour"; attr(bilateral, "net_transfer_convention") <- "outgoing_minus_incoming"
  saveRDS(carray, file.path(output, "sea_countries.RDS")); saveRDS(sarray, file.path(output, "sea_sectors.RDS")); saveRDS(bilateral, file.path(output, "m_countries.RDS"))
  source_notes <- wlv_gloria_panel_source_notes(lapply(provenance, function(x) x$source_accounting))
  numerical_notes <- wlv_gloria_panel_numerical_notes(numerical_by_year)
  labour_by_year <- lapply(provenance, function(x) x$labour_assumptions)
  labour_notes <- wlv_gloria_panel_labour_notes(labour_by_year)
  coverage_notes <- wlv_gloria_panel_coverage_notes()
  structural_changed <- sum(vapply(provenance, function(x) if (is.null(x$numerical_certificate$structural_zero_reconstruction)) 0 else
    x$numerical_certificate$structural_zero_reconstruction$changed_components, numeric(1L)))
  if (structural_changed > 0) {
    numerical_notes$en <- paste(numerical_notes$en, "Structural reconstruction applies only where a stored original A input column is exactly zero, implying λ_j = l_j without a tolerance or sign cutoff; the entire resulting vector is recertified against the original system. Changed coordinates remain in the authenticated numerical envelope.")
    numerical_notes$pt <- paste(numerical_notes$pt, "A reconstrução estrutural aplica-se somente quando a coluna de insumos de A original armazenada é exatamente zero, implicando λ_j = l_j sem tolerância ou corte de sinal; o vetor resultante inteiro é recertificado no sistema original. As coordenadas alteradas permanecem no envelope numérico autenticado.")
  }
  dictionary <- wlv_gloria_panel_dictionary(depreciation_scenario)
  dictionary$description_en <- paste(dictionary$description_en, source_notes$en, labour_notes$en, coverage_notes$en)
  dictionary$description_pt <- paste(dictionary$description_pt, source_notes$pt, labour_notes$pt, coverage_notes$pt)
  if (any(vapply(numerical_by_year, function(x) identical(x$method, "output_scaled_original_posteriori"), logical(1L)))) {
    dictionary$description_en <- paste(dictionary$description_en, "In scaled years, the original native gate remains rejected; acceptance requires an independent certificate on the original stored system. Its bound is global in the infinity norm, not a relative guarantee for each small or zero component. See annual numerical provenance.")
    dictionary$description_pt <- paste(dictionary$description_pt, "Nos anos em escala, o gate nativo original permanece reprovado; a aceitação exige certificado independente no sistema original armazenado. Seu limite é global na norma infinita, não uma garantia relativa para cada componente pequena ou nula. Consulte a proveniência numérica anual.")
  }
  csv <- function(value, name) {
    wlv_gloria_panel_write_csv(value, file.path(output, name), root)
  }
  csv(dictionary, "indicators.csv"); csv(labels, "countries.csv"); csv(sectors, "sectors.csv")
  csv(do.call(rbind, quality), "quality-country.csv"); csv(do.call(rbind, node_quality), "quality-nodes.csv"); csv(do.call(rbind, annual), "annual-summary.csv")
  depreciation_notes <- wlv_gloria_panel_depreciation_notes(depreciation_scenario)
  method_meta <- list(code = method, source = "gloria060", depreciation_scenario = depreciation_scenario,
    name = paste0("GLORIA 060 · nativo · trabalho estimado · ", if (depreciation_scenario == "zero") "D=0" else "CFC/FBCF", " · provisório"),
    description_en = "Native GLORIA 060, 164 regions and 120 sectors; explicit labour assumptions, source employment unit ambiguity (ppl/FTE), strict productive boundary; HFCE reproduction and coverage-qualified surplus rates. Source sales and diagonal supply checks do not imply closure of basic-price input costs without product taxes: see annual accounting provenance. Cross-source comparisons are not harmonized.",
    description_pt = "GLORIA 060 nativo, 164 regiões e 120 setores; hipóteses explícitas de trabalho, ambiguidade da unidade de emprego da fonte (ppl/FTE), recorte produtivo estrito; reprodução HFCE e taxas apenas onde a cobertura econômica é válida. As verificações de vendas e oferta diagonal não implicam fechamento dos custos a preços básicos sem impostos sobre produtos: consulte a proveniência contábil anual. Comparações entre bases não são harmonizadas.")
  method_meta$description_en <- paste(method_meta$description_en, depreciation_notes$en, source_notes$en, labour_notes$en, coverage_notes$en, numerical_notes$en)
  method_meta$description_pt <- paste(method_meta$description_pt, depreciation_notes$pt, source_notes$pt, labour_notes$pt, coverage_notes$pt, numerical_notes$pt)
  method_meta$source_precision_by_year <- source_notes$precision_by_year
  method_meta$numerical_acceptance_by_year <- numerical_by_year
  method_meta$labour_assumptions_by_year <- labour_by_year
  jsonlite::write_json(method_meta, file.path(output, "method.json"), auto_unbox = TRUE, pretty = TRUE, digits = 17)
  jsonlite::write_json(provenance, file.path(output, "provenance.json"), auto_unbox = TRUE, pretty = TRUE, na = "null", digits = 17)
  for (path in names(pins)) a(identical(wlv_gloria_panel_sha(path), pins[[path]]), "Input changed during export")
  files <- list.files(output, recursive = TRUE)
  manifest <- list(schema = "wlvpanel-gloria-extension/1", source = "GLORIA", version = "060", method = method,
    currency = "USD", labour_unit = "hour", value_unit = "abstract_labour_hour", geography = "native164", sectors = 120L,
    status = "provisional_local", complete_for_declared_years = TRUE, years = as.integer(years),
    depreciation_scenario = depreciation_scenario,
    temporal_status_by_year = stats::setNames(as.list(ifelse(as.integer(years) >= 2024L, "source_forecast", "source_historical_estimate")), years),
    source_precision_by_year = source_notes$precision_by_year,
    numerical_acceptance_by_year = numerical_by_year,
    labour_assumptions_by_year = labour_by_year,
    population_warning = "ReadMe ppl versus source release notes FTE; employment is modelled, not an observed headcount",
    capabilities = list(country = TRUE, bilateral = TRUE, sector_detail = TRUE, trade_detail = TRUE, capital_stock = FALSE, profit_rate = FALSE),
    provenance = list(input_sha256 = pins, readme_sha256 = wlv_gloria_panel_sha(readme)),
    files = stats::setNames(lapply(files, function(name) list(sha256 = wlv_gloria_panel_sha(file.path(output, name)), bytes = unname(file.info(file.path(output, name))$size))), files))
  jsonlite::write_json(manifest, file.path(output, "manifest.json"), auto_unbox = TRUE, pretty = TRUE, na = "null", digits = 17)
  invisible(manifest)
}

if (sys.nframe() == 0L) {
  options(encoding = "UTF-8"); if (.Platform$OS.type == "windows") suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
  args <- commandArgs(trailingOnly = TRUE)
  if (length(args) != 4L || args[1] != "--plan" || args[3] != "--output") stop("Use --plan FILE --output DIRECTORY")
  script <- sub("^--file=", "", grep("^--file=", commandArgs(), value = TRUE)[1L])
  root <- normalizePath(file.path(dirname(script), ".."), winslash = "/", mustWork = TRUE)
  wlv_gloria_panel_export(args[2], args[4], Sys.getenv("WLV_CAMPAIGN_ROOT"), root)
}
