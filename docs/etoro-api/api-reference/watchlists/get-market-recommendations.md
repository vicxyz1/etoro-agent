> ## Documentation Index
> Fetch the complete documentation index at: https://api-portal.etoro.com/llms.txt
> Use this file to discover all available pages before exploring further.

# Get market recommendations

> Retrieves personalized market recommendations for the authenticated user.



## OpenAPI

````yaml /api-reference/openapi.json get /api/v1/market-recommendations/{itemsCount}
openapi: 3.0.1
info:
  title: eToro Api
  version: v1.206.0
  description: >-
    eToro’s public API provides access to real-time financial data, trading
    insights, and account management features, allowing developers to integrate
    eToro’s services into their applications. With access to market prices,
    historical data, and social trading information, the API empowers users to
    enhance their trading strategies. Designed for security and scalability, the
    eToro API ensures smooth and reliable integration for a variety of financial
    applications.


    For more details on integrating with eToro's public WebSocket service,
    please refer to the dedicated [WebSocket
    documentation](./websocket/websocket-doc.html).
servers:
  - url: https://public-api.etoro.com
    description: eToro Public API
security: []
tags:
  - name: Agent Portfolios
  - name: Watchlists
  - name: Feeds
  - name: Asset Explorer
  - name: Market Data
  - name: Identity
  - name: Notifications
  - name: PI Data
  - name: Comments
  - name: Trading Demo
  - name: Trading Real
  - name: Users Info
  - name: Deprecated
paths:
  /api/v1/market-recommendations/{itemsCount}:
    get:
      tags:
        - Watchlists
      summary: Get market recommendations
      description: >-
        Retrieves personalized market recommendations for the authenticated
        user.
      operationId: getMarketRecommendations
      parameters:
        - name: x-request-id
          in: header
          required: true
          schema:
            type: string
            format: uuid
            example: 742eb60b-6742-4a4e-8449-07471056a6ae
          description: A unique request identifier.
        - name: x-api-key
          in: header
          required: true
          schema:
            type: string
            format: password
            example: lhgfaslk21490FAScVPkdsb53F9dNkfHG4faZSG5vfjndfcfgdssdgsdHF4663
          description: API key for authentication.
        - name: x-user-key
          in: header
          required: true
          schema:
            type: string
            format: password
            example: >-
              eyJlYW4iOiJVbnJlZ2lzdGVyZWRBcHBsaWNhdGlvbiIsImVrIjoiOE5sZ2cwcW5EUVdROUFNWGpXT2lmOWktZnpidG5KcUlqWGJ3WHJZZkpZcldrbG90ZEhvLVBjSWhQaU8xU1ZtMW84aU1WZGZqN2xWNzFjLXFxLmcybXE1dnh4Q1hUT25xaWRUaTFlcEhmVk1fIn0_
          description: User-specific authentication key.
        - name: itemsCount
          in: path
          description: Number of recommendations to return
          required: true
          schema:
            type: integer
            format: int16
            default: 10
            minimum: 1
            maximum: 100
          example: 10
      responses:
        '200':
          description: Successfully retrieved market recommendations
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/MarketRecommendationsResponse'
        '204':
          description: No recommendations available
components:
  schemas:
    MarketRecommendationsResponse:
      type: object
      description: Response containing market recommendations
      properties:
        ResponseType:
          type: string
          description: Type of recommendation response
          example: Instrument
        Recommendations:
          type: array
          description: List of recommended instrument IDs
          items:
            type: integer
            format: int32
          example:
            - 12345
            - 67890

````