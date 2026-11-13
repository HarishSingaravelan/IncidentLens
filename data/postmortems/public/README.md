# Public postmortems

Not committed. The source ([danluu/post-mortems](https://github.com/danluu/post-mortems)) has no license, so these are downloaded at setup time:

```bash
make kb-public   # or: python scripts/import_public_postmortems.py
```

Each entry becomes `PUB-NNN-<org>.md` with the same frontmatter as internal postmortems (`origin: public`).
