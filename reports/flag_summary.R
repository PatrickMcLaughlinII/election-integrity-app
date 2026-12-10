#!/usr/bin/env Rscript
# Optional R report: reads the flags exported by the app and summarises them.
#
#   python -m eia export-flags --out exports/flags.csv
#   Rscript reports/flag_summary.R exports/flags.csv exports
#
# Uses base R only (no packages to install). Writes into the output folder:
#   flag_summary_by_module.csv, flag_summary.txt, flags_by_module.png
# Flags are discrepancies for human review, not proof of fraud.

args    <- commandArgs(trailingOnly = TRUE)
input   <- if (length(args) >= 1) args[1] else file.path("exports", "flags.csv")
out_dir <- if (length(args) >= 2) args[2] else "exports"

if (!file.exists(input)) stop("Flag file not found: ", input, "  (run: python -m eia export-flags)")
dir.create(out_dir, showWarnings = FALSE, recursive = TRUE)

flags <- read.csv(input, stringsAsFactors = FALSE)
sev_levels <- c("critical", "high", "medium", "low", "info")
flags$severity <- factor(flags$severity, levels = sev_levels)

summary_text <- c(
  "ELECTION INTEGRITY AUDIT - FLAG SUMMARY",
  "Flags are discrepancies for human review. They are not proof of fraud or error.",
  paste("Input file:", input),
  paste("Total flags:", nrow(flags)),
  ""
)

if (nrow(flags) > 0) {
  by_module <- table(flags$module, flags$severity)
  write.csv(as.data.frame.matrix(by_module), file.path(out_dir, "flag_summary_by_module.csv"))
  summary_text <- c(summary_text, "Flags by module and severity:", capture.output(print(by_module)), "")

  top_codes <- sort(table(flags$code), decreasing = TRUE)
  summary_text <- c(summary_text, "Most frequent flag types:",
                    capture.output(print(head(top_codes, 10))))

  png(file.path(out_dir, "flags_by_module.png"), width = 900, height = 520)
  par(mar = c(5, 12, 4, 2))
  colours <- c("#7a1020", "#d92d20", "#f79009", "#fde68a", "#d0d5dd")
  barplot(t(by_module), horiz = TRUE, las = 1, col = colours,
          main = "Flags by module and severity (for human review)", xlab = "Number of flags")
  legend("bottomright", legend = sev_levels, fill = colours)
  dev.off()
} else {
  summary_text <- c(summary_text, "No flags to summarise.")
}

writeLines(summary_text, file.path(out_dir, "flag_summary.txt"))
cat(summary_text, sep = "\n")
cat("\nWrote results to", normalizePath(out_dir), "\n")
