# rwa-filer

Validate a UK regulatory return against the Bank of England’s published rules, inspect the reported cells and write the XBRL filing package. The filer works with returns from any system and is released independently of the RWA calculator.

```sh
uvx rwa-filer@latest validate return.xbrl
```

Read the status line and any missing-template findings. Local validation shows which checks ran. The regulator determines acceptance on upload. Save the validation report and record the package and taxonomy versions for a repeatable review.

- [Validate a sample return and interpret the outcome](https://openafterhours.github.io/rwa_calculator/rwa-filer/)
- [Investigate a finding in the dashboard](https://openafterhours.github.io/rwa_calculator/rwa-filer/dash/)
- [Connect a desktop agent](https://openafterhours.github.io/rwa_calculator/rwa-filer/desktop-agents/)
- [Install the workspace and run the filer tests](https://github.com/OpenAfterHours/rwa_calculator/blob/290856a6084f4caf5371cca624b48e63222f3268/docs/development/workspace.md)
