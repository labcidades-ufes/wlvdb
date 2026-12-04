# Read-only decimal conversion diagnostic; no model solve or source mutation.
args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 10L) stop("Use PREPARED LABOUR OUTPUT_NODES OUTPUT_LABOUR READR_NODES READR_LABOUR JSON_NODES JSON_LABOUR EXACT_NODES EXACT_LABOUR")
source("renv/activate.R", local = TRUE)
reader <- new.env(parent = baseenv())
sys.source("scripts/run_gloria_year.R", reader)
read <- function(path) utils::read.csv(path, stringsAsFactors = FALSE, check.names = FALSE,
  colClasses = c(country = "character", sector = "character"), encoding = "UTF-8")
write <- function(value, path) {
  printable <- value
  is_numeric <- vapply(value, is.numeric, logical(1L))
  for (field in names(value)[is_numeric]) {
    printable[[field]] <- sprintf("%.17g", value[[field]])
    printable[[field]][is.na(value[[field]])] <- NA_character_
  }
  utils::write.csv(printable, path, row.names = FALSE, na = "", fileEncoding = "UTF-8")
}
source_paths <- c(file.path(args[1], "nodes.csv"), args[2])
for (index in seq_along(source_paths)) {
  frame <- read(source_paths[index])
  write(frame, args[2 + index])
  write(reader$wlv_gloria_read_csv(source_paths[index]), args[8 + index])
  lexical <- utils::read.csv(source_paths[index], colClasses = "character", check.names = FALSE,
    stringsAsFactors = FALSE, encoding = "UTF-8", na.strings = c("", "NA"))
  json <- lexical
  for (field in names(frame)[vapply(frame, is.numeric, logical(1L))]) {
    tokens <- lexical[[field]]; tokens[is.na(tokens)] <- "null"
    json[[field]] <- jsonlite::fromJSON(paste0("[", paste(tokens, collapse = ","), "]"))
  }
  write(json, args[6 + index])
  for (field in names(frame)[vapply(frame, is.numeric, logical(1L))])
    lexical[[field]] <- readr::parse_double(lexical[[field]], na = c("", "NA"))
  write(lexical, args[4 + index])
}
