# Orbitline billing service

Orbitline is the billing service of the Halcyon platform. Orbitline stores invoices in Postgres and publishes payment events to NATS.

## Ownership

Orbitline was designed by Mira Castellanos in 2023. The payments team owns Orbitline and is on call for it around the clock.

## Retries

Orbitline retries failed card payments three times before it marks an invoice overdue. Overdue invoices are reported to the Ledgerline service every night.
