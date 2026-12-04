# Read-only persisted lambda/fingerprint diagnostic; no model solve.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 2L) stop("Use RUN OUTPUT")
source("renv/activate.R", local = TRUE)
reader <- new.env(parent = baseenv())
sys.source("scripts/run_gloria_year.R", reader)
dir.create(args[2], recursive = TRUE, showWarnings = FALSE)
nodes <- reader$wlv_gloria_read_csv(file.path(args[1], "nodes.csv"))
solution <- readRDS(file.path(args[1], "native-solution.rds"))
lambda <- solution$lambda
stopifnot(is.numeric(lambda), length(lambda) == nrow(nodes))
labels <- paste(nodes$country, nodes$sector, sep = " :: ")
stopifnot(identical(names(lambda), labels))
payload <- paste(enc2utf8(labels), sprintf("%.17g", as.numeric(lambda)), sep = "\t", collapse = "\n")
csv_payload <- paste(enc2utf8(labels), sprintf("%.17g", nodes$lambda_hours_per_usd), sep = "\t", collapse = "\n")
writeBin(as.numeric(lambda), file.path(args[2], "lambda-rds.bin"), size = 8L, endian = "little")
writeBin(nodes$lambda_hours_per_usd, file.path(args[2], "lambda-csv-exact.bin"), size = 8L, endian = "little")
writeBin(charToRaw(enc2utf8(payload)), file.path(args[2], "lambda-r-payload.txt"))
writeBin(charToRaw(enc2utf8(csv_payload)), file.path(args[2], "lambda-r-csv-payload.txt"))
result <- list(run = normalizePath(args[1], winslash = "/"),
  csv_rds_exact_identical = identical(unname(lambda), nodes$lambda_hours_per_usd),
  rds_fingerprint = unclass(as.character(openssl::md5(charToRaw(enc2utf8(payload))))),
  csv_fingerprint = unclass(as.character(openssl::md5(charToRaw(enc2utf8(csv_payload))))),
  nodes = length(lambda), additional_dense_solve = FALSE)
jsonlite::write_json(result, file.path(args[2], "r-diagnostic.json"), auto_unbox = TRUE, pretty = TRUE, digits = NA)
print(result)
