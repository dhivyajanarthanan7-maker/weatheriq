"""Update page_search to show improved two-column save UI."""
import pathlib

p = pathlib.Path("app/dashboard.py")
text = p.read_text(encoding="utf-8")

OLD = (
    '        if st.button("Save location"):\n'
    '            try:\n'
    '                st.success(f"Saved with location_id = {save_location(matches[idx])}")\n'
    '                st.cache_data.clear()\n'
    '                st.caption("Fetch its data with: `python -m etl.run_ingestion --all`")\n'
    '            except (ValueError, RuntimeError) as exc:\n'
    '                st.error(str(exc))'
)

NEW = (
    '        col_save, col_hint = st.columns(2)\n'
    '        if col_save.button("💾 Save location"):\n'
    '            try:\n'
    '                lid = save_location(matches[idx])\n'
    '                st.success(f"Saved with location_id = {lid}")\n'
    '                st.cache_data.clear()\n'
    '                st.info(\n'
    '                    "New city saved! Trigger ingestion to fetch its weather data:\\n\\n"\n'
    '                    "`docker compose run --rm worker python -m etl.run_ingestion --all --history-days 90`\\n\\n"\n'
    '                    "Or fire the **daily-ingestion** deployment from the "\n'
    '                    "[Prefect UI](http://localhost:4200/deployments)."\n'
    '                )\n'
    '            except (ValueError, RuntimeError) as exc:\n'
    '                st.error(str(exc))\n'
    '        col_hint.caption(\n'
    '            "After saving, run ingestion or trigger the **daily-ingestion** Prefect flow "\n'
    '            "to fetch weather + AQ data for this city."\n'
    '        )'
)

if OLD in text:
    text = text.replace(OLD, NEW)
    p.write_text(text, encoding="utf-8")
    print("SUCCESS: page_search updated.")
else:
    # Try with \r\n line endings
    OLD_CRLF = OLD.replace('\n', '\r\n')
    if OLD_CRLF in text:
        text = text.replace(OLD_CRLF, NEW)
        p.write_text(text, encoding="utf-8")
        print("SUCCESS (CRLF): page_search updated.")
    else:
        print("FAILED: could not find the target block.")
        # Show context around st.button Save location
        idx = text.find('st.button("Save location")')
        if idx >= 0:
            print("Found at char index", idx)
            print(repr(text[max(0,idx-200):idx+300]))
