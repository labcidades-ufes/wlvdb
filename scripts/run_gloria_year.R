#!/usr/bin/env Rscript
# GLORIA 060 annual WLV runner; outputs remain inside the active local campaign.
wlv_gloria_sha <- function(path) {
  stream <- file(path, "rb"); on.exit(close(stream))
  unname(unclass(as.character(openssl::sha256(stream))))
}

wlv_gloria_read_csv <- function(path, classes = NULL) {
  # Base R's decimal conversion can differ by one ULP from correctly rounded
  # binary64. Type inference does not decide the numeric values: JSON's number
  # parser converts the original validated decimal tokens directly instead.
  raw <- utils::read.csv(path, check.names = FALSE, stringsAsFactors = FALSE,
    colClasses = "character", na.strings = c("", "NA"), encoding = "UTF-8")
  if (is.null(classes)) {
    classes <- vapply(raw, function(column) {
      inferred <- utils::type.convert(column, as.is = TRUE)
      if (is.integer(inferred)) "integer" else if (is.numeric(inferred)) "numeric" else
        if (is.logical(inferred)) "logical" else "character"
    }, character(1L))
    classes[names(raw) %in% c("country", "sector", "partner", "category")] <- "character"
  }
  if (length(classes) != ncol(raw) || anyNA(classes) ||
      !all(classes %in% c("character", "logical", "integer", "numeric")))
    stop("Invalid explicit CSV column classes.", call. = FALSE)
  result <- raw
  for (index in seq_along(classes)) {
    values <- raw[[index]]; type <- classes[index]
    if (type == "character") next
    if (type == "logical") {
      if (any(!is.na(values) & !values %in% c("TRUE", "FALSE", "T", "F")))
        stop("Invalid logical CSV value.", call. = FALSE)
      result[[index]] <- as.logical(values)
      next
    }
    present <- !is.na(values)
    grammar <- "^-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?$"
    if (any(!grepl(grammar, values[present], perl = TRUE)))
      stop(paste("Invalid decimal CSV token:", names(raw)[index]), call. = FALSE)
    values[!present] <- "null"
    converted <- if (length(values)) jsonlite::fromJSON(
      paste0("[", paste(values, collapse = ","), "]")) else numeric()
    if (is.null(converted) || is.list(converted)) converted <- rep(NA_real_, length(values))
    converted <- as.numeric(converted)
    if (length(converted) != length(values) || any(!is.finite(converted[present])))
      stop("Nonfinite or nonconformable decimal CSV conversion.", call. = FALSE)
    if (type == "integer") {
      if (any(converted[present] != trunc(converted[present])) ||
          any(abs(converted[present]) > .Machine$integer.max))
        stop("Integer CSV value is outside its exact range.", call. = FALSE)
      converted <- as.integer(converted)
    }
    result[[index]] <- converted
  }
  result
}

wlv_gloria_write_csv <- function(value, path) {
  # The standard CSV printer uses 15 digits. Source monetary values and labour
  # totals may require all 17 digits to preserve their binary64 representation.
  numeric_columns <- vapply(value, is.numeric, logical(1L))
  text_columns <- vapply(value, is.character, logical(1L))
  printable <- value
  for (field in names(value)[numeric_columns]) {
    printable[[field]] <- sprintf("%.17g", value[[field]])
    printable[[field]][is.na(value[[field]])] <- NA_character_
  }
  utils::write.csv(printable, path, row.names = FALSE, na = "", fileEncoding = "UTF-8",
    quote = which(text_columns))
  classes <- vapply(value, function(column) {
    if (is.character(column)) "character" else if (is.logical(column)) "logical" else
      if (is.integer(column)) "integer" else if (is.numeric(column)) "numeric" else NA_character_
  }, character(1L))
  back <- wlv_gloria_read_csv(path, classes)
  if (nrow(back) != nrow(value) || !identical(names(back), names(value)))
    stop("CSV dimensions changed during serialization.", call. = FALSE)
  for (field in names(value)[text_columns]) if (!identical(value[[field]], back[[field]]))
    stop(paste("UTF-8 text round trip failed:", field), call. = FALSE)
  for (field in names(value)[numeric_columns]) {
    original <- value[[field]]; recovered <- back[[field]]
    if (!all((is.na(original) & is.na(recovered)) |
        (!is.na(original) & !is.na(recovered) & original == recovered)))
      stop(paste("Exact numeric CSV round trip failed:", field), call. = FALSE)
  }
  invisible(TRUE)
}

wlv_gloria_run <- function(input, output, labour_path, root, campaign,
    depreciation = "zero", mask = "productive_strict") {
  root <- normalizePath(root, winslash = "/", mustWork = TRUE)
  library <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/lib/gloria_calculation.R"), library)
  sys.source(file.path(root, "scripts/lib/gloria_solver.R"), library)
  sys.source(file.path(root, "scripts/lib/eora_schur_certificate.R"), library)
  assert <- library$wlv_gloria_assert
  campaign <- normalizePath(campaign, winslash = "/", mustWork = TRUE)
  record <- jsonlite::fromJSON(file.path(campaign, ".campaign.json"))
  assert(identical(tolower(dirname(campaign)), tolower(file.path(root, "temp"))) &&
    basename(campaign) != "054" && identical(record$schema, "wlv-campaign/1") &&
    identical(record$id, basename(campaign)) && identical(record$status, "active"),
    "An active current-repository campaign is required.")
  inside <- function(path, exists = TRUE) {
    resolved <- normalizePath(path, winslash = "/", mustWork = exists)
    assert(startsWith(tolower(resolved), paste0(tolower(campaign), "/")), "Path escapes active campaign.")
    resolved
  }
  inside(tempdir())
  assert(startsWith(tolower(normalizePath(tempdir(), winslash = "/")),
    paste0(tolower(campaign), "/scratch/")), "TEMP/TMP/TMPDIR must point to campaign scratch.")
  input <- inside(input); labour_path <- inside(labour_path)
  labour_metadata_path <- inside(file.path(dirname(labour_path), "labour.metadata.json"))
  output <- inside(output, FALSE)
  assert(!dir.exists(output) || !length(list.files(output, all.files = TRUE, no.. = TRUE)),
    "Refusing to overwrite an existing execution; use a fresh output directory.")
  assert(mask %in% c("productive_strict", "productive_broad") &&
    depreciation %in% c("zero", "gfcf_positive_cfc"), "Unknown mask or depreciation policy.")
  metadata <- jsonlite::fromJSON(inside(file.path(input, "metadata.json")))
  library$wlv_gloria_metadata(metadata)
  message("Authenticating GLORIA ", metadata$year, " input files and labour provenance.")
  input_names <- c("Z.bin", "Y.bin", "nodes.csv", "demands.csv", "metadata.json")
  input_paths <- stats::setNames(vapply(file.path(input, input_names), inside, character(1L)), input_names)
  input_hashes <- vapply(input_paths, wlv_gloria_sha, character(1L))
  assert(all(setdiff(input_names, "metadata.json") %in% names(metadata$files)),
    "Incomplete authenticated input manifest.")
  for (name in setdiff(input_names, "metadata.json")) {
    entry <- metadata$files[[name]]
    assert(is.list(entry) && identical(tolower(entry$sha256), input_hashes[[name]]),
      paste("Input hash mismatch:", name))
    if (!is.null(entry$path)) assert(identical(entry$path, name), "Unsafe input manifest path.")
    if (!is.null(entry$bytes)) assert(entry$bytes == file.info(input_paths[[name]])$size,
      paste("Input byte count mismatch:", name))
  }
  labour_metadata <- jsonlite::fromJSON(labour_metadata_path, simplifyVector = FALSE)
  labour_hash <- wlv_gloria_sha(labour_path)
  labour_metadata_hash <- wlv_gloria_sha(labour_metadata_path)
  assert(identical(labour_metadata$schema, "wlv-gloria-labour/1") &&
    identical(labour_metadata$currency, "USD") &&
    identical(labour_metadata$hours_unit, "hour") &&
    labour_metadata$people_unit %in% c("gloria_modelled_employment", "gloria_modelled_employment_unit", "fte") &&
    labour_metadata$hours_assumptions$operational_source_employment %in% c("fte_proxy", "headcount_proxy") &&
    identical(as.integer(labour_metadata$year), as.integer(metadata$year)),
    "Missing or incompatible authenticated annual labour provenance.")
  assert(identical(tolower(labour_metadata$files[[basename(labour_path)]]$sha256), labour_hash),
    "Labour hash mismatch or missing labour manifest.")
  nodes_pin <- labour_metadata$inputs[["nodes.csv"]]$sha256
  assert(identical(tolower(nodes_pin), input_hashes[["nodes.csv"]]),
    "Labour provenance is not pinned to these frozen GLORIA nodes.")
  assert(length(labour_metadata$policies) > 0L, "Labour imputation policies must be recorded.")
  bootstrap <- new.env(parent = baseenv())
  sys.source(file.path(root, "scripts/runtime_bootstrap.R"), bootstrap)
  code_paths <- unique(c("scripts/run_gloria_year.R", "scripts/lib/gloria_calculation.R",
    "scripts/lib/gloria_solver.R", "scripts/lib/eora_schur_certificate.R",
    "scripts/run_eora_year.R", "scripts/runtime_bootstrap.R", bootstrap$wlv_runtime_definition_manifest()))
  code_hashes <- stats::setNames(vapply(file.path(root, code_paths), wlv_gloria_sha, character(1L)), code_paths)
  runtime <- as.list(bootstrap$wlv_load_runtime(root))
  runtime$wlv_eora_schur_certificate <- library$wlv_eora_schur_certificate
  engine <- new.env(parent = baseenv()); sys.source(file.path(root, "scripts/run_eora_year.R"), engine)
  read_csv <- wlv_gloria_read_csv
  nodes <- read_csv(input_paths[["nodes.csv"]]); demands <- read_csv(input_paths[["demands.csv"]])
  labour <- read_csv(labour_path)
  read_matrix <- function(name, nr, nc) {
    path <- input_paths[[name]]; count <- as.double(nr) * nc
    assert(file.info(path)$size == count * 8, paste("Binary dimensions disagree:", name))
    message("Reading ", name, ": ", nr, " x ", nc, " float64 values (",
      format(count * 8 / 2^30, digits = 4), " GiB).")
    stream <- file(path, "rb"); on.exit(close(stream))
    values <- readBin(stream, "double", n = count, size = 8L, endian = "little")
    assert(length(values) == count, paste("Incomplete binary read:", name))
    matrix(values, nr, nc)
  }
  # File authentication and the labour/source pin precede numeric computation.
  library$wlv_gloria_align(labour, nodes)
  started <- proc.time()[["elapsed"]]
  dir.create(output, recursive = TRUE, showWarnings = FALSE); output <- inside(output)
  message("Calculating GLORIA 060/", metadata$year, "/", mask, "/", depreciation,
    ": ", nrow(nodes), " country-sector coordinates.")
  result <- tryCatch(library$wlv_gloria_calculate(nodes, demands,
    read_matrix("Z.bin", nrow(nodes), nrow(nodes)),
    read_matrix("Y.bin", nrow(nodes), nrow(demands)), labour, metadata, runtime, engine,
    depreciation, mask, progress = message), error = function(error) {
      jsonlite::write_json(list(schema = "wlv-gloria-rejection/1", accepted = FALSE,
        reason = conditionMessage(error), inputs = as.list(input_hashes),
        labour_sha256 = labour_hash, labour_metadata_sha256 = labour_metadata_hash,
        code_sha256 = as.list(code_hashes)), file.path(output, "rejection.json"),
        pretty = TRUE, auto_unbox = TRUE, na = "null")
      stop(error)
    })
  for (name in c("nodes", "countries", "bilateral", "baskets", "capital_profile", "income_coverage", "diagnostics")) {
    path <- file.path(output, paste0(name, ".csv")); value <- result[[name]]
    wlv_gloria_write_csv(value, path)
  }
  saveRDS(result$detail, file.path(output, "trade-detail.rds"))
  assert(identical(readRDS(file.path(output, "trade-detail.rds")), result$detail),
    "Trade detail round trip failed.")
  saveRDS(result$solution, file.path(output, "native-solution.rds"))
  certificate_path <- file.path(output, "numerical-certificate.json")
  jsonlite::write_json(result$solution$numerical_certificate, certificate_path,
    pretty = TRUE, auto_unbox = TRUE, digits = 17, na = "null")
  result$totals$numerical_acceptance$original_certificate <- list(
    path = "numerical-certificate.json", sha256 = wlv_gloria_sha(certificate_path))
  result$totals$elapsed_seconds <- proc.time()[["elapsed"]] - started
  result$totals$labour_policies <- labour_metadata$policies
  result$totals$source_employment_unit <- labour_metadata$people_unit
  result$totals$employment_population <- labour_metadata$hours_assumptions$employment_population
  result$totals$operational_source_employment <- labour_metadata$hours_assumptions$operational_source_employment
  result$totals$population_assumption <- labour_metadata$hours_assumptions$population_assumption
  result$totals$hours_scope <- labour_metadata$hours_assumptions$hours_scope
  result$totals$code_sha256 <- as.list(code_hashes)
  result$totals$csv_numeric_representation <- list(
    parser = "jsonlite validated original decimal tokens to binary64",
    source_csv_numeric_lexemes_preserved = TRUE,
    writer = "17 significant digits; exact numeric and UTF-8 text round trip")
  result$totals$runtime <- utils::capture.output(utils::sessionInfo())
  jsonlite::write_json(result$totals, file.path(output, "totals.json"),
    pretty = TRUE, auto_unbox = TRUE, digits = 17, na = "null")
  assert(identical(unname(vapply(input_paths, wlv_gloria_sha, character(1L))), unname(input_hashes)) &&
    identical(wlv_gloria_sha(labour_path), labour_hash) &&
    identical(wlv_gloria_sha(labour_metadata_path), labour_metadata_hash), "Input changed during calculation.")
  assert(identical(unname(vapply(file.path(root, code_paths), wlv_gloria_sha, character(1L))),
    unname(code_hashes)), "Runtime code changed during calculation.")
  output_names <- c(paste0(c("nodes", "countries", "bilateral", "baskets", "capital_profile", "income_coverage", "diagnostics"), ".csv"),
    "trade-detail.rds", "native-solution.rds", "numerical-certificate.json", "totals.json")
  receipt <- list(schema = "wlv-gloria-annual-completion/1", source = "GLORIA", version = "060",
    year = metadata$year, mask = mask, depreciation = depreciation, currency = "USD", labour_unit = "hour",
    inputs = as.list(input_hashes), labour_sha256 = labour_hash, labour_metadata_sha256 = labour_metadata_hash,
    labour_path = labour_path, labour_metadata_path = labour_metadata_path,
    code_sha256 = as.list(code_hashes), files = as.list(stats::setNames(
      vapply(file.path(output, output_names), wlv_gloria_sha, character(1L)), output_names)),
    native_solver_returned = isTRUE(result$totals$numerical_acceptance$native_original_certificate_passed) ||
      isTRUE(result$totals$numerical_acceptance$scaled_native_certificate_passed), numerical_policy_unchanged = TRUE,
    numerical_acceptance = result$totals$numerical_acceptance,
    csv_numeric_representation = result$totals$csv_numeric_representation,
    source_flows_preserved = TRUE, exact_rds_round_trip = TRUE,
    trade_detail = list(path = "trade-detail.rds", format = "rds",
      sha256 = wlv_gloria_sha(file.path(output, "trade-detail.rds")), exact_round_trip = TRUE),
    source_cfc = result$totals$source_cfc, cfc_used = result$totals$cfc_used,
    completed_utc = format(Sys.time(), tz = "UTC", usetz = TRUE))
  jsonlite::write_json(receipt, file.path(output, "annual-native-receipt.json"),
    pretty = TRUE, auto_unbox = TRUE, digits = 17)
  message("Completed GLORIA 060/", metadata$year, "; beta=", format(result$totals$beta_hours_per_usd, digits = 12))
  invisible(receipt)
}

if (sys.nframe() == 0L) {
  args <- commandArgs(trailingOnly = TRUE)
  if (!length(args) || length(args) %% 2L) stop("Use --input DIR --output DIR --labour FILE [--mask productive_strict|productive_broad] [--depreciation gfcf_positive_cfc|zero].")
  opts <- stats::setNames(as.list(args[seq.int(2L, length(args), 2L)]),
    sub("^--", "", args[seq.int(1L, length(args), 2L)]))
  if (anyDuplicated(names(opts)) || !all(c("input", "output", "labour") %in% names(opts)) ||
      !all(names(opts) %in% c("input", "output", "labour", "mask", "depreciation"))) stop("Invalid GLORIA runner arguments.")
  script <- sub("^--file=", "", grep("^--file=", commandArgs(), value = TRUE)[[1L]])
  root <- normalizePath(file.path(dirname(script), ".."), winslash = "/", mustWork = TRUE)
  Sys.setenv(RENV_PROJECT = root); source(file.path(root, "renv/activate.R"), local = TRUE)
  if (.Platform$OS.type == "windows" && !isTRUE(l10n_info()[["UTF-8"]])) suppressWarnings(Sys.setlocale("LC_CTYPE", ".UTF-8"))
  if (!isTRUE(l10n_info()[["UTF-8"]])) stop("A UTF-8 locale is required.")
  wlv_gloria_run(opts$input, opts$output, opts$labour, root, Sys.getenv("WLV_CAMPAIGN_ROOT"),
    if (is.null(opts$depreciation)) "zero" else opts$depreciation,
    if (is.null(opts$mask)) "productive_strict" else opts$mask)
}
