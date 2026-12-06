using System.Net;
using System.Net.Http;
using System.Web.Http;
using System.Web.Http.Description;
using Shop.Core;

namespace Shop.Web.Controllers
{
    public class OrdersController : ApiController
    {
        private readonly IOrderService _orders;

        public OrdersController(IOrderService orders)
        {
            _orders = orders;
        }

        [ResponseType(typeof(Order))]
        public IHttpActionResult Get(int id)
        {
            var order = _orders.Find(id);
            if (order == null) return NotFound();
            return Ok(order);
        }

        public HttpResponseMessage Post([FromBody] Order order)
        {
            if (order == null) return Request.CreateResponse(HttpStatusCode.BadRequest);
            return Request.CreateResponse(HttpStatusCode.Created, order);
        }
    }
}
