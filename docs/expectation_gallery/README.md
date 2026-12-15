# README

## Accepting pull requests

Before ANY pull request introducing a new Expectation is accepted, be sure to check out the contributor's branch locally (using the [GitHub CLI tool](https://cli.github.com) with `gh pr checkout {PR-NUMBER}`) and run the `build_gallery.py` script against that new Expectation!

```
source venv/bin/activate

cd assets/scripts

python ./build_gallery.py --backends "pandas, spark, sqlite, postgresql" expect_whatever_new_snake_case_name
```

> See: [The build_gallery.py script in your local environment](https://github.com/great-expectations/great_expectations/blob/develop/docs/expectation_gallery/1-the-build_gallery.py-script.md#the-build_gallerypy-script-in-your-local-environment)

## Troubleshooting

### ExpectationNotFoundError raised in `get_expectation_impl`

This will happen if the `CamelCaseName` (Expectation class name) and `snake_case_name` (file name that has the definition of the Expectation class) do not match. **Look very closely** for the typo and either rename the class or the file name.
