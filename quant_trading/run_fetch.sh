# run_fetch.sh
python cli.py fetch taiwan_stock_info
python cli.py fetch taiwan_stock_daily --start 2015-01-01
python cli.py fetch taiwan_stock_financial_statement --start 2015-01-01
python cli.py fetch taiwan_stock_balance_sheet --start 2015-01-01