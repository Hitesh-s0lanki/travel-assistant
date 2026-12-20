# IRCTC Smart Agentic Booking

> An AI-powered railway journey discovery and booking assistant for India.

## 1. Vision

Help travellers find the best bookable railway journey, even when direct trains are unavailable, through natural-language search, intelligent alternatives and data-driven recommendations.

## 2. Problem Statement

- Travellers manually search multiple trains, dates, stations and travel classes.
- Direct trains may be waitlisted even when alternative journeys have confirmed seats.
- Discovering connecting trains and split-ticket opportunities requires manual effort.
- Tatkal demand is difficult to anticipate without historical availability data.
- Travellers must balance fare, journey duration, availability and convenience themselves.
- Availability can change before a traveller completes a booking.

## 3. Proposed Solution

- Provide a conversational AI agent that understands travel requirements.
- Search railway data across multiple routes, dates, stations, classes and eligible quotas.
- Generate and rank direct, connecting and split-ticket journey options.
- Recommend Tatkal strategies using permitted historical availability observations.
- Monitor availability and notify travellers about suitable opportunities.
- Redirect travellers to authorised booking channels, with direct booking considered only through approved integrations.

## 4. Target Users

- Travellers struggling to find confirmed railway tickets.
- Last-minute and Tatkal travellers.
- Frequent intercity travellers and students.
- Budget-conscious travellers and families.
- Travellers willing to use nearby stations or connecting trains.

## 5. Core Features

### 5.1 AI Travel Assistant

- Natural-language journey search in English, Hindi and eventually regional languages.
- Extract origin, destination, travel dates, passenger count, budget and preferences.
- Ask follow-up questions only when essential information is missing.
- Explain recommendations and allow users to refine results conversationally.
- Remember travel preferences with user consent.

### 5.2 Smart Train Discovery

- Search direct trains across eligible boarding and destination stations.
- Discover nearby stations using geographical distance and practical transfer options.
- Compare flexible travel dates, classes, quotas, fares and availability.
- Filter by departure time, arrival time, journey duration and passenger count.
- Display the source and timestamp of availability information.

### 5.3 Intelligent Journey Optimisation

- Find connecting journeys when direct trains are unavailable.
- Discover split-ticket options across consecutive segments of the same train.
- Check that every segment is available for the requested passengers.
- Account for boarding rules, possible berth changes and separate ticket requirements.
- Validate transfer buffers, station changes and overnight connections.
- Rank journeys by availability, total cost, travel time, convenience and transfer risk.
- Present trade-offs instead of claiming a guaranteed best option.

### 5.4 Tatkal Intelligence

- Collect permitted, timestamped availability snapshots around Tatkal booking windows.
- Analyse historical demand by train, route, class, weekday, season and holidays.
- Measure observed availability depletion and waitlist movement.
- Compare potential Tatkal alternatives before the booking window opens.
- Recommend backup trains, classes and routes.
- Show estimated booking chances only when sufficient historical evidence exists.
- Clearly distinguish historical patterns from live availability and future predictions.

### 5.5 Waitlist Intelligence

- Track historical waitlist movement where reliable data is available.
- Estimate confirmation probability by train, class, quota and journey date.
- Recommend confirmed alternatives to waitlisted journeys.
- Provide confidence indicators and explain prediction limitations.

### 5.6 Availability Monitoring

- Monitor selected trains, routes, dates and classes within provider rate limits.
- Notify users when matching seats become available or availability improves.
- Notify users before relevant Tatkal windows.
- Allow users to configure and cancel alerts.
- Revalidate availability before directing users to booking.

### 5.7 Booking Assistant

- Present the selected itinerary, fare estimate and booking requirements.
- Redirect users to authorised railway booking platforms.
- Support separate booking steps for multi-ticket journeys.
- Integrate direct booking only after obtaining the required authorisation.
- Require explicit user confirmation before any future purchase or payment.
- Never bypass CAPTCHA, OTP, queues, booking restrictions or Tatkal controls.

### 5.8 Post-Booking Assistance

- PNR status tracking.
- Train delay, cancellation and schedule-change alerts.
- Journey reminders and boarding information.
- Alternative journey suggestions following disruptions.

## 6. Key Differentiators

- Conversational travel planning rather than fixed search filters alone.
- Automated exploration of alternative station combinations.
- Availability-aware connecting journey discovery.
- Same-train split-ticket discovery.
- Historical Tatkal demand analysis and backup strategy recommendations.
- Personalised journey ranking with explainable trade-offs.
- Proactive availability monitoring across alternative journeys.
- One interface for search, decision support and post-booking assistance.

These are intended product differentiators; their uniqueness against existing competitors must be validated separately.

## 7. Example User Journey

**User:** I want to travel from Mumbai to Jodhpur tomorrow, under ₹2,000. I need a confirmed ticket and can change trains once.

1. The agent extracts travel requirements and resolves relevant stations.
2. The search engine checks direct trains and eligible classes.
3. If suitable direct tickets are unavailable, it explores nearby stations and connecting journeys.
4. It checks segment availability, total estimated cost and transfer feasibility.
5. It ranks matching itineraries and explains the trade-offs.
6. If no suitable confirmed option exists, it offers Tatkal strategies or availability alerts.
7. The user selects an itinerary and continues through an authorised booking channel.

## 8. Agentic Architecture

- **Orchestrator:** Understand user intent, plan searches and coordinate tools.
- **Train Search Agent:** Retrieve schedules, fares and availability.
- **Route Optimisation Engine:** Compute direct, connecting and split-ticket options using deterministic algorithms.
- **Tatkal Intelligence Agent:** Interpret historical demand and recommend alternatives.
- **Recommendation Engine:** Rank verified journey options against user preferences.
- **Monitoring Service:** Run scheduled availability checks and notifications.
- **Booking Assistant:** Manage authorised booking handoffs and future approved integrations.

The LLM coordinates and explains results; it must not invent availability, fares, schedules or booking confirmations.

## 9. Railway Data Requirements

- Station codes, names and geographical coordinates.
- Train numbers, schedules, stops and operating days.
- Seat availability by route segment, date, class and quota.
- Fare estimates and booking eligibility information.
- Historical availability snapshots and waitlist movement.
- PNR status, running status and cancellation information.
- Source timestamps, provider limits and data freshness metadata.

Evaluate authorised or licensed railway data providers before selecting an API. Commercial usage rights, accuracy, coverage, historical data access, rate limits and pricing remain unverified.

## 10. MVP Scope

- Conversational railway journey search.
- Station and train schedule discovery.
- Live or provider-current seat availability and fare estimates.
- Nearby station alternatives.
- One-transfer connecting journeys.
- Same-train split-ticket discovery where data supports it.
- Ranked journey recommendations with reasons.
- Authorised booking redirection.
- Basic availability alerts and permitted historical data collection.

## 11. Future Scope

- Historical Tatkal prediction models.
- Waitlist confirmation prediction.
- Multi-transfer journey optimisation.
- Multilingual voice assistant.
- Personalised travel recommendations.
- Disruption-aware journey replanning.
- Approved direct ticket booking and payment integration.
- Multimodal alternatives involving buses or flights.
- B2B journey optimisation API.

## 12. Business Model

- Free basic journey search and recommendations.
- Premium subscription for advanced intelligence and additional monitoring features.
- Approved booking referral or affiliate revenue, where permitted.
- Licensed B2B journey intelligence APIs for travel businesses.

Pricing and willingness to pay must be validated with users.

## 13. Success Metrics

- Percentage of searches returning a feasible itinerary matching user constraints.
- Percentage of unavailable direct searches with a viable alternative.
- Availability accuracy at booking handoff.
- Median and p95 search response times.
- Estimated fare savings and journey-time trade-offs.
- Alert usefulness and notification-to-booking conversion, where measurable.
- Prediction calibration and accuracy once historical models are introduced.
- Repeat usage and user satisfaction.

## 14. Constraints and Risks

- Railway API access, licensing, costs and rate limits are critical dependencies.
- Availability may change between search and booking; no seat is guaranteed until confirmed by the booking system.
- Split and connecting journeys may involve separate bookings, berth changes and missed-connection risks.
- Historical datasets may be incomplete or biased; predictions require validation.
- Passenger data, PNRs and preferences must be protected and collected only as needed.
- Booking automation must comply with applicable railway and IRCTC rules.
- Do not imply official IRCTC affiliation; final product branding is yet to be selected.

## 15. Product Principles

- Confirmed and feasible options before speculative recommendations.
- Verified railway data before LLM-generated assumptions.
- Transparent trade-offs and prediction uncertainty.
- User control over bookings, payments and notifications.
- Compliance-first data access and booking integration.
- Build the journey intelligence engine before expanding into autonomous booking.
